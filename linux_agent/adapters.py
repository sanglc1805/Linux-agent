"""Configuration-file adapters with validation, backup, test and rollback.

Each adapter owns the syntax/semantic rules for one config family and an
optional external test command. The registry provides the shared, atomic
backup/apply/rollback mechanics so no write can bypass validation or testing.
"""

from __future__ import annotations

import difflib
import hashlib
import ipaddress
import json
import os
import re
import shlex
import shutil
import tempfile
import time
from pathlib import Path
from typing import Any, Callable

from .config import ROOT, Config
from .errors import ToolExecutionError, ValidationError
from .runner import run
from .runtime import Runtime
from .security import redact_secrets, safe_path, truncate_bytes, validate_backup_id

MAX_CONFIG_BYTES = 1024 * 1024
MAX_BACKUP_LIST = 100


def _text_bytes(text: str, label: str = "Configuration") -> bytes:
    if not isinstance(text, str):
        raise ValidationError(f"{label} must be a string.")
    if "\x00" in text:
        raise ValidationError(f"{label} must not contain NUL bytes.")
    data = text.encode("utf-8")
    if len(data) > MAX_CONFIG_BYTES:
        raise ValidationError(f"{label} is larger than {MAX_CONFIG_BYTES // 1024} KiB.")
    return data


def _check_control_chars(text: str, label: str) -> None:
    for index, char in enumerate(text):
        if char in "\n\r\t":
            continue
        if ord(char) < 32 and char not in "\n\r\t":
            raise ValidationError(f"{label} contains a control character at offset {index}.")


def _quotes_balanced(line: str, *, allow_doubled_single: bool = False) -> bool:
    quote: str | None = None
    escaped = False
    index = 0
    while index < len(line):
        char = line[index]
        if escaped:
            escaped = False
            index += 1
            continue
        if char == "\\" and quote != "'":
            escaped = True
            index += 1
            continue
        if quote:
            if char == quote:
                if allow_doubled_single and quote == "'" and index + 1 < len(line) and line[index + 1] == "'":
                    index += 2
                    continue
                quote = None
        elif char in {"'", '"'}:
            quote = char
        index += 1
    return quote is None


def _size_bytes(value: str) -> int:
    match = re.fullmatch(r"(\d+)([kKmMgGtT]?[bB]?)?", value.strip())
    if not match:
        raise ValueError("not a size")
    number = int(match.group(1))
    unit = (match.group(2) or "b").lower().rstrip("b") or "b"
    multiplier = {"b": 1, "k": 1024, "m": 1024**2, "g": 1024**3, "t": 1024**4}[unit[0]]
    return number * multiplier


# --------------------------------------------------------------------- adapters
class Adapter:
    name: str = ""
    title: str = ""
    description: str = ""
    default_roots: tuple[str, ...] = ()

    def matches(self, path: Path) -> bool:
        raise NotImplementedError

    def kind(self, path: Path) -> str:
        return self.name

    def validate(self, path: Path, text: str) -> list[str]:
        raise NotImplementedError

    def external_test(self, candidate: Path) -> tuple[bool, str]:
        return True, "No external validator for this adapter; static validator passed."

    def extra_details(self) -> dict[str, Any]:
        return {}


class PostgresqlAdapter(Adapter):
    name = "postgresql"
    title = "PostgreSQL (postgresql.conf, pg_hba.conf)"
    description = "Validates PostgreSQL main settings or host-based auth entries."
    default_roots = ("/etc/postgresql", "/var/lib/pgsql", "/var/lib/postgresql")

    _HBA_TYPES = {"local", "host", "hostssl", "hostnossl"}
    _HBA_METHODS = {
        "trust",
        "reject",
        "scram-sha-256",
        "scram-sha-256-plus",
        "md5",
        "password",
        "peer",
        "ident",
        "cert",
        "ldap",
        "pam",
        "gss",
        "sspi",
        "krb5",
        "radius",
        "bsd",
    }
    _BOOL = {"on", "off", "true", "false", "yes", "no", "1", "0"}
    _ENUMS = {
        "wal_level": {"minimal", "replica", "logical"},
        "log_min_messages": {"debug5", "debug4", "debug3", "debug2", "debug1", "info", "notice", "warning", "error", "log", "fatal", "panic"},
        "log_min_error_statement": {"debug5", "debug4", "debug3", "debug2", "debug1", "info", "notice", "warning", "error", "log", "fatal", "panic"},
        "ssl": _BOOL,
        "ssl_prefer_server_ciphers": _BOOL,
        "logging_collector": _BOOL,
        "fsync": _BOOL,
        "synchronous_commit": {"on", "off", "local", "remote_write", "remote_apply", "true", "false", "yes", "no", "1", "0"},
    }
    _SIZE_KEYS = {"shared_buffers", "work_mem", "maintenance_work_mem", "effective_cache_size", "wal_buffers", "temp_buffers", "max_wal_size", "min_wal_size"}
    _INT_KEYS = {"port": (1, 65535), "max_connections": (1, 100000), "listen_backlog": (1, 10000), "max_worker_processes": (0, 10000)}

    def matches(self, path: Path) -> bool:
        return path.name in {"postgresql.conf", "pg_hba.conf"} or (
            path.name.endswith(".conf") and path.parent.name.startswith("postgresql")
        )

    def kind(self, path: Path) -> str:
        return "pg_hba.conf" if path.name == "pg_hba.conf" else "postgresql.conf"

    def validate(self, path: Path, text: str) -> list[str]:
        _text_bytes(text)
        _check_control_chars(text, "PostgreSQL config")
        warnings: list[str] = []
        if self.kind(path) == "pg_hba.conf":
            return self._validate_hba(text, warnings)
        return self._validate_conf(text, warnings)

    def _validate_conf(self, text: str, warnings: list[str]) -> list[str]:
        seen: dict[str, int] = {}
        for number, raw in enumerate(text.splitlines(), 1):
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            if not _quotes_balanced(raw, allow_doubled_single=True):
                raise ValidationError(f"postgresql.conf:{number}: unbalanced quote.")
            content = raw.split("#", 1)[0].strip() if "'" not in raw and '"' not in raw else raw.strip()
            match = re.match(r"^([A-Za-z_][A-Za-z0-9_.-]*)\s*(?:=\s*(.*)|\s+(.*))?$", content)
            if not match:
                raise ValidationError(f"postgresql.conf:{number}: expected 'name = value' or an include directive.")
            key = match.group(1).lower()
            value = (match.group(2) if match.group(2) is not None else match.group(3) or "").strip()
            if key in {"include", "include_if_exists", "include_dir"}:
                if not value or value[0] not in {"'", '"'}:
                    raise ValidationError(f"postgresql.conf:{number}: {key} requires a quoted path.")
                continue
            if not value:
                raise ValidationError(f"postgresql.conf:{number}: {key} has no value.")
            if key in seen:
                warnings.append(f"line {number}: duplicate setting {key}; the last value wins")
            seen[key] = number
            raw_value = value.split("#", 1)[0].strip() if value[:1] not in {"'", '"'} else value
            if len(raw_value) >= 2 and raw_value[0] == raw_value[-1] and raw_value[0] in {"'", '"'}:
                inner = raw_value[1:-1]
                if key == "listen_addresses" and not inner:
                    raise ValidationError(f"postgresql.conf:{number}: listen_addresses must not be empty.")
                continue
            if key == "port":
                try:
                    port = int(raw_value)
                except ValueError as exc:
                    raise ValidationError(f"postgresql.conf:{number}: port must be an integer.") from exc
                if not 1 <= port <= 65535:
                    raise ValidationError(f"postgresql.conf:{number}: port must be 1-65535.")
            elif key in self._INT_KEYS:
                try:
                    number_value = int(raw_value)
                except ValueError as exc:
                    raise ValidationError(f"postgresql.conf:{number}: {key} must be an integer.") from exc
                low, high = self._INT_KEYS[key]
                if not low <= number_value <= high:
                    raise ValidationError(f"postgresql.conf:{number}: {key} must be {low}-{high}.")
            elif key in self._SIZE_KEYS:
                try:
                    _size_bytes(raw_value)
                except (ValueError, KeyError) as exc:
                    raise ValidationError(f"postgresql.conf:{number}: {key} has an invalid size {raw_value!r}.") from exc
            elif key in self._ENUMS and raw_value.lower() not in self._ENUMS[key]:
                raise ValidationError(f"postgresql.conf:{number}: invalid value {raw_value!r} for {key}.")
            elif key in {"max_connections", "superuser_reserved_connections"} and not raw_value.isdigit():
                raise ValidationError(f"postgresql.conf:{number}: {key} must be a non-negative integer.")
            elif not raw_value:
                raise ValidationError(f"postgresql.conf:{number}: empty value for {key}.")
        return warnings

    def _validate_hba(self, text: str, warnings: list[str]) -> list[str]:
        for number, raw in enumerate(text.splitlines(), 1):
            stripped = raw.strip()
            if not stripped or stripped.startswith("#"):
                continue
            try:
                tokens = shlex.split(stripped, comments=True, posix=True)
            except ValueError as exc:
                raise ValidationError(f"pg_hba.conf:{number}: {exc}") from exc
            if not tokens:
                continue
            kind = tokens[0].lower()
            if kind not in self._HBA_TYPES:
                raise ValidationError(
                    f"pg_hba.conf:{number}: first field must be one of {', '.join(sorted(self._HBA_TYPES))}."
                )
            minimum = 4 if kind == "local" else 5
            if len(tokens) < minimum:
                raise ValidationError(f"pg_hba.conf:{number}: expected at least {minimum} fields for {kind}.")
            method = tokens[3] if kind == "local" else tokens[4]
            if method.lower() not in self._HBA_METHODS:
                raise ValidationError(f"pg_hba.conf:{number}: unknown authentication method {method!r}.")
            if kind != "local":
                address = tokens[3]
                if address not in {"all", "samehost", "samenet"}:
                    try:
                        if "/" in address:
                            ipaddress.ip_network(address, strict=False)
                        else:
                            ipaddress.ip_address(address)
                    except ValueError:
                        # Hostnames are valid in pg_hba.conf address fields.
                        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.:-]{0,252}", address):
                            raise ValidationError(f"pg_hba.conf:{number}: invalid address {address!r}.")
                if method.lower() == "trust":
                    warnings.append(f"line {number}: 'trust' allows passwordless access from {address}")
            elif method.lower() == "trust":
                warnings.append(f"line {number}: 'trust' allows passwordless local access")
            for option in tokens[minimum:]:
                if "=" not in option and option not in {"clientcert", "verify-ca", "verify-full"}:
                    raise ValidationError(f"pg_hba.conf:{number}: invalid option {option!r}.")
        return warnings


class RedisAdapter(Adapter):
    name = "redis"
    title = "Redis (redis.conf)"
    description = "Validates redis.conf directives, booleans and numeric bounds."
    default_roots = ("/etc/redis",)
    _BOOL = {"yes", "no"}
    _DIRECTIVES = {
        "bind", "protected-mode", "port", "tcp-backlog", "unixsocket", "unixsocketperm",
        "timeout", "tcp-keepalive", "daemonize", "supervised", "pidfile", "loglevel",
        "logfile", "syslog-enabled", "syslog-ident", "syslog-facility", "databases",
        "always-show-logo", "save", "stop-writes-on-bgsave-error", "rdbcompression",
        "rdbchecksum", "dbfilename", "dir", "requirepass", "masterauth", "acllog-max-len",
        "aclfile", "user", "appendonly", "appendfilename", "appendfsync", "no-appendfsync-on-rewrite",
        "auto-aof-rewrite-percentage", "auto-aof-rewrite-min-size", "aof-load-truncated",
        "aof-use-rdb-preamble", "lua-time-limit", "slowlog-log-slower-than", "slowlog-max-len",
        "latency-monitor-threshold", "notify-keyspace-events", "hash-max-listpack-entries",
        "hash-max-listpack-value", "list-max-listpack-size", "set-max-intset-entries",
        "zset-max-listpack-entries", "zset-max-listpack-value", "hll-sparse-max-bytes",
        "maxmemory", "maxmemory-policy", "maxmemory-samples", "maxmemory-clients",
        "replicaof", "slaveof", "masteruser", "replica-read-only", "slave-read-only",
        "replica-serve-stale-data", "replica-priority", "min-replicas-to-write",
        "min-replicas-max-lag", "cluster-enabled", "cluster-config-file", "cluster-node-timeout",
        "cluster-announce-ip", "cluster-announce-port", "cluster-announce-bus-port",
        "tls-port", "tls-cert-file", "tls-key-file", "tls-ca-cert-file", "tls-auth-clients",
        "tls-protocols", "tls-ciphers", "tls-ciphersuites", "tls-prefer-server-ciphers",
        "io-threads", "io-threads-do-reads", "lazyfree-lazy-eviction", "lazyfree-lazy-expire",
        "lazyfree-lazy-server-del", "activerehashing", "hz", "dynamic-hz", "include",
        "rename-command", "enable-protected-configs", "enable-debug-command",
        "enable-module-command", "proc-title-template", "locale-collate", "list-max-ziplist-size",
    }
    _POLICIES = {
        "volatile-lru", "volatile-lfu", "volatile-random", "volatile-ttl", "allkeys-lru",
        "allkeys-lfu", "allkeys-random", "noeviction",
    }

    def matches(self, path: Path) -> bool:
        return path.suffix.lower() == ".conf" and ("redis" in path.name.lower() or "redis" in str(path.parent).lower())

    def kind(self, path: Path) -> str:
        return "redis.conf"

    def validate(self, path: Path, text: str) -> list[str]:
        _text_bytes(text)
        _check_control_chars(text, "Redis config")
        warnings: list[str] = []
        for number, raw in enumerate(text.splitlines(), 1):
            stripped = raw.strip()
            if not stripped or stripped.startswith("#"):
                continue
            try:
                tokens = shlex.split(stripped, comments=True, posix=True)
            except ValueError as exc:
                raise ValidationError(f"redis.conf:{number}: {exc}") from exc
            if not tokens:
                continue
            key = tokens[0].lower()
            args = tokens[1:]
            if key not in self._DIRECTIVES:
                raise ValidationError(f"redis.conf:{number}: unknown directive {tokens[0]!r}.")
            if key in {"save"}:
                if not args:
                    raise ValidationError(f"redis.conf:{number}: save requires seconds and changes, or an empty string.")
                if args != [""] and (len(args) != 2 or not all(re.fullmatch(r"\d+", item) for item in args)):
                    raise ValidationError(f"redis.conf:{number}: save expects two non-negative integers.")
                continue
            if key in {"rename-command"}:
                if len(args) not in {2}:
                    raise ValidationError(f"redis.conf:{number}: rename-command expects two arguments.")
                continue
            if not args:
                raise ValidationError(f"redis.conf:{number}: {key} requires a value.")
            first = args[0]
            if key in {"protected-mode", "daemonize", "appendonly", "stop-writes-on-bgsave-error",
                       "rdbcompression", "rdbchecksum", "cluster-enabled", "tls-cluster",
                       "lazyfree-lazy-eviction", "lazyfree-lazy-expire", "lazyfree-lazy-server-del",
                       "dynamic-hz", "replica-read-only", "slave-read-only"}:
                if first.lower() not in self._BOOL:
                    raise ValidationError(f"redis.conf:{number}: {key} expects yes or no.")
            elif key in {"port", "tls-port"}:
                if not first.isdigit() or not 0 <= int(first) <= 65535:
                    raise ValidationError(f"redis.conf:{number}: {key} must be 0-65535.")
            elif key in {"timeout", "databases", "tcp-keepalive", "tcp-backlog", "maxclients",
                         "hash-max-listpack-entries", "hash-max-listpack-value",
                         "set-max-intset-entries", "zset-max-listpack-entries",
                         "zset-max-listpack-value", "hll-sparse-max-bytes", "maxmemory-samples",
                         "hz", "io-threads", "slowlog-max-len", "latency-monitor-threshold",
                         "auto-aof-rewrite-percentage"}:
                if not re.fullmatch(r"-?\d+", first):
                    raise ValidationError(f"redis.conf:{number}: {key} must be an integer.")
                if key in {"databases", "io-threads", "hz"} and int(first) < 1:
                    raise ValidationError(f"redis.conf:{number}: {key} must be positive.")
                if key == "timeout" and int(first) < 0:
                    raise ValidationError(f"redis.conf:{number}: timeout must be non-negative.")
            elif key in {"maxmemory", "auto-aof-rewrite-min-size"}:
                try:
                    _size_bytes(first)
                except (ValueError, KeyError) as exc:
                    raise ValidationError(f"redis.conf:{number}: {key} needs a size such as 256mb.") from exc
            elif key == "maxmemory-policy":
                if first not in self._POLICIES:
                    raise ValidationError(f"redis.conf:{number}: invalid maxmemory-policy {first!r}.")
            elif key == "appendfsync":
                if first not in {"always", "everysec", "no"}:
                    raise ValidationError(f"redis.conf:{number}: appendfsync must be always, everysec or no.")
            elif key in {"loglevel"}:
                if first not in {"debug", "verbose", "notice", "warning", "nothing"}:
                    raise ValidationError(f"redis.conf:{number}: invalid loglevel {first!r}.")
            if key == "requirepass":
                if len(first) < 8:
                    warnings.append(f"line {number}: requirepass is shorter than 8 characters")
                warnings.append(f"line {number}: this file contains a Redis password (values are redacted in tool output)")
        return warnings


class SshAdapter(Adapter):
    name = "ssh"
    title = "OpenSSH (sshd_config)"
    description = "Validates sshd_config keywords, ports, booleans and Match blocks."
    default_roots = ("/etc/ssh",)
    _BOOL = {
        "passwordauthentication", "pubkeyauthentication", "challengeresponseauthentication",
        "kbdinteractiveauthentication", "usepam", "x11forwarding", "permitemptypasswords",
        "strictmodes", "printmotd", "printlastlog", "permituserenvironment", "allowagentforwarding",
        "allowtcpforwarding", "disableforwarding", "gatewayports", "permittunnel",
        "permituserrc", "compression", "tcpkeepalive", "usedns", "exposeauthmethods",
    }
    _ENUMS = {
        "permitrootlogin": {"yes", "no", "prohibit-password", "without-password", "forced-commands-only"},
        "allowtcpforwarding": {"yes", "no", "all", "local", "remote"},
        "gatewayports": {"yes", "no", "clientspecified"},
        "loglevel": {"quiet", "fatal", "error", "info", "verbose", "debug", "debug1", "debug2", "debug3"},
        "permittunnel": {"yes", "no", "point-to-point", "ethernet"},
        "streamlocalbindmask": {"yes", "no"},
    }
    _KEYWORDS = {
        "acceptenv", "addressfamily", "allowagentforwarding", "allowgroups", "allowstreamlocalforwarding",
        "allowtcpforwarding", "allowuserenvironment", "allowusers", "authenticationmethods",
        "authorizedkeyscommand", "authorizedkeyscommanduser", "authorizedkeysfile",
        "authorizedprincipalsfile", "banner", "casignaturealgorithms", "channeltimeout",
        "challengeresponseauthentication", "ciphers", "clientalivecountmax", "clientaliveinterval",
        "compression", "denygroups", "denyusers", "disableforwarding", "exposeauthmethods",
        "fingerprinthash", "forcecommand", "gatewayports", "gssapiauthentication", "gssapicleanupcredentials",
        "hostbasedauthentication", "hostcertificate", "hostkey", "hostkeyagent", "hostkeyalgorithms",
        "ignoreuserknownhosts", "ignorerhosts", "include", "ipqos", "kbdinteractiveauthentication",
        "kerberosauthentication", "kerberosorlocalpasswd", "kerberosticketcleanup", "kexalgorithms",
        "listenaddress", "logingracetime", "loglevel", "logverbose", "macs", "match",
        "maxauthtries", "maxsessions", "maxstartups", "modulifile", "passwordauthentication",
        "permitemptypasswords", "permitlisten", "permitopen", "permitrootlogin", "permittunnel",
        "permituserenvironment", "permituserrc", "persourcemaxstartups", "persourcenetblocksize",
        "pidfile", "port", "printlastlog", "printmotd", "pubkeyacceptedalgorithms",
        "pubkeyacceptedkeytypes", "pubkeyauthentication", "rekeylimit", "requiredrsasize",
        "revokedkeys", "rdomain", "securitykeyprovider", "setenv", "streamlocalbindmask",
        "streamlocalbindunlink", "strictmodes", "subsystem", "syslogfacility", "tcpkeepalive",
        "trustedusercakeys", "usedns", "usegro", "usepam", "versionaddendum", "x11displayoffset",
        "x11forwarding", "x11uselocalhost", "xauthlocation",
    }

    def matches(self, path: Path) -> bool:
        if path.name == "sshd_config" or path.name.startswith("sshd_config."):
            return True
        return path.parent.name == "sshd_config.d" and path.suffix == ".conf"

    def kind(self, path: Path) -> str:
        return "sshd_config"

    def validate(self, path: Path, text: str) -> list[str]:
        _text_bytes(text)
        _check_control_chars(text, "sshd_config")
        warnings: list[str] = []
        in_match = False
        for number, raw in enumerate(text.splitlines(), 1):
            stripped = raw.strip()
            if not stripped or stripped.startswith("#"):
                continue
            if not _quotes_balanced(raw):
                raise ValidationError(f"sshd_config:{number}: unbalanced quote.")
            if "#" in stripped:
                stripped = stripped.split("#", 1)[0].strip()
            match = re.match(r"^([A-Za-z][A-Za-z0-9]*)(?:\s*=\s*|\s+)(.+)$", stripped)
            if not match:
                raise ValidationError(f"sshd_config:{number}: expected 'Keyword value'.")
            keyword = match.group(1).lower()
            value = match.group(2).strip()
            if keyword not in self._KEYWORDS:
                raise ValidationError(f"sshd_config:{number}: unknown keyword {match.group(1)!r}.")
            if keyword == "match":
                if not re.match(r"^(all|(user|group|host|address|localaddress|localport|rdomain)\s+\S+)", value, re.I):
                    raise ValidationError(f"sshd_config:{number}: invalid Match condition.")
                in_match = True
                continue
            if keyword == "include":
                if not value:
                    raise ValidationError(f"sshd_config:{number}: include requires a path.")
                continue
            if keyword == "port":
                parts = value.split()
                if len(parts) != 1 or not parts[0].isdigit() or not 1 <= int(parts[0]) <= 65535:
                    raise ValidationError(f"sshd_config:{number}: Port must be 1-65535.")
            elif keyword in self._BOOL:
                if value.lower() not in {"yes", "no"}:
                    raise ValidationError(f"sshd_config:{number}: {keyword} expects yes or no.")
            elif keyword in self._ENUMS:
                if value.lower() not in self._ENUMS[keyword]:
                    raise ValidationError(f"sshd_config:{number}: invalid value {value!r} for {keyword}.")
            elif keyword in {"maxauthtries", "maxsessions", "clientalivecountmax", "clientaliveinterval",
                             "maxstartups", "persourcemaxstartups", "logingracetime", "fingerprinthash"}:
                if keyword == "loglevel":
                    continue
                if keyword == "fingerprinthash":
                    if value.upper() not in {"MD5", "SHA256"}:
                        raise ValidationError(f"sshd_config:{number}: FingerprintHash must be MD5 or SHA256.")
                elif keyword == "maxstartups":
                    if not re.fullmatch(r"\d+(:\d+:\d+)?", value):
                        raise ValidationError(f"sshd_config:{number}: invalid MaxStartups value.")
                elif not value.isdigit():
                    raise ValidationError(f"sshd_config:{number}: {keyword} must be an integer.")
            elif keyword == "subsystem":
                parts = value.split(None, 1)
                if len(parts) != 2:
                    raise ValidationError(f"sshd_config:{number}: Subsystem expects a name and command.")
            if in_match and keyword == "permitrootlogin" and value.lower() == "yes":
                warnings.append(f"line {number}: PermitRootLogin yes inside Match block")
        return warnings

    def external_test(self, candidate: Path) -> tuple[bool, str]:
        sshd = shutil.which("sshd") or ("/usr/sbin/sshd" if Path("/usr/sbin/sshd").is_file() else None)
        if not sshd:
            return True, "sshd binary not found; static validator passed."
        result = run([sshd, "-t", "-f", str(candidate)], timeout=15, max_bytes=8000)
        return result.ok, result.output or ("sshd -t passed" if result.ok else "sshd -t failed")


class CronAdapter(Adapter):
    name = "cron"
    title = "cron (/etc/cron.d)"
    description = "Validates /etc/cron.d entries (5 schedule fields + user + command)."
    default_roots = ("/etc/cron.d",)
    _MONTHS = {"jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
               "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12}
    _DOWS = {"sun": 0, "mon": 1, "tue": 2, "wed": 3, "thu": 4, "fri": 5, "sat": 6}

    def matches(self, path: Path) -> bool:
        return path.parent.name == "cron.d" or path.parent.parent.name == "cron.d"

    def kind(self, path: Path) -> str:
        return "cron.d"

    def validate(self, path: Path, text: str) -> list[str]:
        _text_bytes(text)
        _check_control_chars(text, "cron file")
        warnings: list[str] = []
        if path.parent.name == "cron.d" and not re.fullmatch(r"[A-Za-z0-9_-]+", path.name):
            raise ValidationError(
                "Files directly in /etc/cron.d must not contain dots or other special characters."
            )
        for number, raw in enumerate(text.splitlines(), 1):
            stripped = raw.strip()
            if not stripped or stripped.startswith("#"):
                continue
            if raw != raw.lstrip():
                raise ValidationError(f"cron:{number}: indented lines are not valid cron entries.")
            if re.match(r"^[A-Za-z_][A-Za-z0-9_]*\s*=", stripped):
                key, value = stripped.split("=", 1)
                if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key.strip()):
                    raise ValidationError(f"cron:{number}: invalid environment variable name.")
                if not value.strip():
                    warnings.append(f"line {number}: environment variable {key.strip()} is empty")
                continue
            parts = stripped.split(None, 6)
            if len(parts) < 7:
                raise ValidationError(
                    f"cron:{number}: expected five schedule fields, a user and a command."
                )
            minute, hour, dom, month, dow, user, command = parts
            self._field(minute, 0, 59, {}, f"cron:{number}: minute")
            self._field(hour, 0, 23, {}, f"cron:{number}: hour")
            self._field(dom, 1, 31, {}, f"cron:{number}: day of month")
            self._field(month, 1, 12, self._MONTHS, f"cron:{number}: month")
            self._field(dow, 0, 7, self._DOWS, f"cron:{number}: day of week")
            if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]*|\d+", user):
                raise ValidationError(f"cron:{number}: invalid user {user!r}.")
            if not command.strip():
                raise ValidationError(f"cron:{number}: command must not be empty.")
        return warnings

    def _field(self, field: str, low: int, high: int, names: dict[str, int], label: str) -> None:
        if not field:
            raise ValidationError(f"{label}: empty field.")
        for item in field.split(","):
            if not item:
                raise ValidationError(f"{label}: empty list item in {field!r}.")
            base, _, step_text = item.partition("/")
            if step_text and (not step_text.isdigit() or int(step_text) < 1):
                raise ValidationError(f"{label}: invalid step in {item!r}.")
            if base == "*":
                continue
            if "-" in base:
                start_text, _, end_text = base.partition("-")
                start = self._value(start_text, names, label)
                end = self._value(end_text, names, label)
                if start > end:
                    raise ValidationError(f"{label}: range start exceeds end in {item!r}.")
            else:
                value = self._value(base, names, label)
            if not low <= value <= high:
                raise ValidationError(f"{label}: value {item!r} out of range {low}-{high}.")

    def _value(self, text: str, names: dict[str, int], label: str) -> int:
        lowered = text.lower()
        if lowered in names:
            return names[lowered]
        if not text.isdigit():
            raise ValidationError(f"{label}: invalid value {text!r}.")
        return int(text)


class ComposeAdapter(Adapter):
    name = "compose"
    title = "Docker Compose"
    description = "Validates Compose YAML with static checks and docker compose config."
    default_roots = ("/etc/docker/compose", "/srv", "/opt")

    def matches(self, path: Path) -> bool:
        return bool(re.fullmatch(r"(docker-)?compose([.-][A-Za-z0-9_.-]+)?\.ya?ml", path.name, re.I))

    def kind(self, path: Path) -> str:
        return "docker-compose"

    def validate(self, path: Path, text: str) -> list[str]:
        _text_bytes(text)
        _check_control_chars(text, "Compose file")
        warnings: list[str] = []
        lines = text.splitlines()
        nonempty = [line for line in lines if line.strip() and not line.lstrip().startswith("#")]
        if not nonempty:
            raise ValidationError("Compose file is empty.")
        top_keys: set[str] = set()
        in_services = False
        service_indent: int | None = None
        service_entries = 0
        for number, raw in enumerate(lines, 1):
            stripped = raw.strip()
            if not stripped or stripped.startswith("#"):
                continue
            if "\t" in raw[: len(raw) - len(raw.lstrip())]:
                raise ValidationError(f"compose:{number}: tabs are not allowed for YAML indentation.")
            if not _quotes_balanced(raw) and not raw.lstrip().startswith("#"):
                # Quotes can span YAML block scalars; only flag obviously unbalanced single-line values.
                if not re.search(r"[:>|]\s*[|>][-+]?\s*$", raw):
                    warnings.append(f"line {number}: unbalanced quote (verify block scalars)")
            indent = len(raw) - len(raw.lstrip(" "))
            if indent == 0:
                if stripped.startswith("---") or stripped.startswith("..."):
                    continue
                match = re.match(r"^([A-Za-z0-9_.-]+)\s*:", stripped)
                if not match:
                    raise ValidationError(f"compose:{number}: expected a top-level key.")
                key = match.group(1)
                if key in top_keys:
                    raise ValidationError(f"compose:{number}: duplicate top-level key {key!r}.")
                top_keys.add(key)
                in_services = key == "services"
                service_indent = None
                continue
            if in_services:
                if service_indent is None:
                    service_indent = indent
                if indent == service_indent and not stripped.startswith("-"):
                    if not re.match(r"^[A-Za-z0-9_.-]+\s*:", stripped):
                        raise ValidationError(f"compose:{number}: invalid service definition.")
                    service_entries += 1
                elif indent < service_indent:
                    raise ValidationError(f"compose:{number}: unexpected indentation.")
        if "services" not in top_keys:
            raise ValidationError("Compose file must define a top-level 'services:' mapping.")
        if service_entries == 0:
            raise ValidationError("Compose file has no services defined.")
        if "version" in top_keys:
            warnings.append("top-level 'version' is obsolete in modern Docker Compose")
        return warnings

    def external_test(self, candidate: Path) -> tuple[bool, str]:
        docker = shutil.which("docker")
        if not docker:
            return True, "docker CLI not found; static validator passed."
        version = run([docker, "compose", "version"], timeout=10, max_bytes=4000)
        if not version.ok:
            return True, "Docker Compose plugin not available; static validator passed."
        result = run(
            [docker, "compose", "-f", str(candidate), "config", "--quiet"],
            timeout=20,
            max_bytes=8000,
            env={"HOME": str(Path.home())},
        )
        return result.ok, result.output or ("docker compose config passed" if result.ok else "docker compose config failed")


class SystemdAdapter(Adapter):
    name = "systemd"
    title = "systemd unit files"
    description = "Validates systemd unit sections, keys and required ExecStart."
    default_roots = ("/etc/systemd/system", "/run/systemd/system", "/lib/systemd/system", "/usr/lib/systemd/system")
    _SUFFIXES = {".service", ".socket", ".timer", ".target", ".mount", ".path", ".slice", ".scope", ".device", ".swap", ".automount"}
    _SECTIONS = {"Unit", "Service", "Socket", "Timer", "Install", "Mount", "Path", "Slice", "Scope", "Swap", "Automount", "X-"}
    _SERVICE_TYPES = {"simple", "exec", "forking", "oneshot", "dbus", "notify", "notify-reload", "idle"}
    _KNOWN_KEYS = {
        "Unit": {"Description", "Documentation", "Requires", "Requisite", "Wants", "BindsTo", "PartOf", "Upholds",
                 "Conflicts", "Before", "After", "OnFailure", "OnSuccess", "PropagatesReloadTo", "ReloadPropagatedFrom",
                 "JoinsNamespaceOf", "RequiresMountsFor", "OnFailureJobMode", "IgnoreOnIsolate", "StopWhenUnneeded",
                 "RefuseManualStart", "RefuseManualStop", "AllowIsolate", "DefaultDependencies", "CollectMode",
                 "FailureAction", "SuccessAction", "StartLimitIntervalSec", "StartLimitBurst", "StartLimitAction"},
        "Service": {"Type", "ExecStart", "ExecStartPre", "ExecStartPost", "ExecStop", "ExecStopPost", "ExecReload",
                    "Restart", "RestartSec", "RemainAfterExit", "User", "Group", "WorkingDirectory", "Environment",
                    "EnvironmentFile", "Nice", "TimeoutStartSec", "TimeoutStopSec", "KillMode", "KillSignal",
                    "StandardOutput", "StandardError", "LimitNOFILE", "LimitNPROC", "PrivateTmp", "ProtectSystem",
                    "ProtectHome", "NoNewPrivileges", "ReadWritePaths", "ReadOnlyPaths", "RuntimeDirectory",
                    "StateDirectory", "PIDFile", "BusName", "NotifyAccess", "RestartPreventExitStatus",
                    "RestartForceExitStatus", "SuccessExitStatus", "UMask", "SyslogIdentifier"},
        "Socket": {"ListenStream", "ListenDatagram", "ListenSequentialPacket", "ListenFIFO", "ListenSpecial",
                   "ListenNetlink", "Accept", "Service", "SocketMode", "DirectoryMode", "PassCredentials", "MaxConnections"},
        "Timer": {"OnCalendar", "OnActiveSec", "OnBootSec", "OnStartupSec", "OnUnitActiveSec", "OnUnitInactiveSec",
                  "Persistent", "AccuracySec", "RandomizedDelaySec", "Unit", "WakeSystem", "RemainAfterElapse"},
        "Install": {"WantedBy", "RequiredBy", "Alias", "Also", "DefaultInstance", "UpheldBy"},
    }

    def matches(self, path: Path) -> bool:
        return path.suffix in self._SUFFIXES

    def kind(self, path: Path) -> str:
        return "systemd"

    def validate(self, path: Path, text: str) -> list[str]:
        _text_bytes(text)
        _check_control_chars(text, "systemd unit")
        warnings: list[str] = []
        if path.suffix not in self._SUFFIXES:
            raise ValidationError(f"Unsupported systemd unit suffix {path.suffix!r}.")
        section: str | None = None
        sections: dict[str, dict[str, list[str]]] = {}
        current_key: str | None = None
        current_lines: list[str] = []
        logical: list[tuple[int, str]] = []
        buffer = ""
        start_line = 0
        for number, raw in enumerate(text.splitlines(), 1):
            if raw.endswith("\\") and not raw.lstrip().startswith(("#", ";")):
                if not buffer:
                    start_line = number
                buffer += raw[:-1] + " "
                continue
            if buffer:
                logical.append((start_line, buffer + raw))
                buffer = ""
            else:
                logical.append((number, raw))
        if buffer:
            logical.append((start_line, buffer))
        for number, raw in logical:
            stripped = raw.strip()
            if not stripped or stripped.startswith(("#", ";")):
                continue
            if stripped.startswith("[") and stripped.endswith("]"):
                name = stripped[1:-1].strip()
                if not name or (name not in self._SECTIONS and not name.startswith("X-")):
                    raise ValidationError(f"unit:{number}: unsupported section [{name}].")
                section = name
                sections.setdefault(section, {})
                continue
            if section is None:
                raise ValidationError(f"unit:{number}: key/value outside a section.")
            if "=" not in stripped:
                raise ValidationError(f"unit:{number}: expected Key=Value.")
            key, value = stripped.split("=", 1)
            key = key.strip()
            if not re.fullmatch(r"[A-Za-z][A-Za-z0-9]*", key):
                raise ValidationError(f"unit:{number}: invalid key {key!r}.")
            known = self._KNOWN_KEYS.get(section)
            if known is not None and key not in known and not section.startswith("X-"):
                warnings.append(f"line {number}: unknown-to-adapter key {section}.{key}")
            sections.setdefault(section, {}).setdefault(key, []).append(value.strip())
        if not sections:
            raise ValidationError("Unit file contains no settings.")
        if path.suffix == ".service":
            service = sections.get("Service")
            if not service:
                raise ValidationError("A .service unit must contain a [Service] section.")
            types = service.get("Type", ["simple"])
            if types[-1] not in self._SERVICE_TYPES:
                raise ValidationError(f"Invalid service Type {types[-1]!r}.")
            starts = service.get("ExecStart")
            if not starts or not any(value for value in starts):
                raise ValidationError("A .service unit requires ExecStart=.")
            for value in starts:
                if not value:
                    continue
                command = value.lstrip("-@+!:")
                if not command.startswith("/"):
                    raise ValidationError(f"ExecStart must use an absolute executable path: {value!r}.")
        return warnings

    def external_test(self, candidate: Path) -> tuple[bool, str]:
        analyzer = shutil.which("systemd-analyze")
        if not analyzer:
            return True, "systemd-analyze not found; static validator passed."
        result = run([analyzer, "verify", "--man=no", str(candidate)], timeout=20, max_bytes=8000)
        if not result.ok and "Unknown option" in result.output:
            result = run([analyzer, "verify", str(candidate)], timeout=20, max_bytes=8000)
        return result.ok, result.output or ("systemd-analyze verify passed" if result.ok else "systemd-analyze verify failed")


# --------------------------------------------------------------------- registry
class AdapterRegistry:
    def __init__(self, config: Config, runtime: Runtime | None = None) -> None:
        self.config = config
        self.runtime = runtime
        self.adapters: dict[str, Adapter] = {
            adapter.name: adapter
            for adapter in (
                PostgresqlAdapter(),
                RedisAdapter(),
                SshAdapter(),
                CronAdapter(),
                ComposeAdapter(),
                SystemdAdapter(),
            )
        }

    # ------------------------------------------------------------------ paths
    def get(self, name: str) -> Adapter:
        key = (name or "").strip().lower()
        adapter = self.adapters.get(key)
        if adapter is None:
            raise ValidationError(
                f"Unknown adapter {name!r}. Supported: {', '.join(sorted(self.adapters))}."
            )
        return adapter

    def _extra_roots(self) -> list[Path]:
        raw = self.config.raw.get("config_adapters", {}) or {}
        roots: list[Path] = []
        for item in raw.get("roots", []) or []:
            path = Path(str(item)).expanduser()
            roots.append(path if path.is_absolute() else self.config.root / path)
        env_roots = os.environ.get("LINUX_AGENT_CONFIG_ROOTS", "")
        for item in env_roots.split(os.pathsep):
            item = item.strip()
            if item:
                roots.append(Path(item).expanduser())
        return roots

    def roots_for(self, adapter: Adapter) -> list[Path]:
        roots = [Path(item) for item in adapter.default_roots]
        for extra in self._extra_roots():
            if extra not in roots:
                roots.append(extra)
        return roots

    def backup_dir(self) -> Path:
        env = os.environ.get("LINUX_AGENT_CONFIG_BACKUP_DIR")
        if env:
            return Path(env).expanduser()
        raw = (self.config.raw.get("config_adapters", {}) or {}).get("backup_dir", "logs/config-backups")
        path = Path(str(raw)).expanduser()
        return path if path.is_absolute() else self.config.root / path

    def resolve(self, adapter_name: str, raw_path: str) -> tuple[Adapter, Path]:
        adapter = self.get(adapter_name)
        resolved = safe_path(raw_path, self.roots_for(adapter), base=self.config.root)
        if resolved.exists() and not resolved.is_file():
            raise ValidationError(f"Not a regular file: {resolved}")
        if not adapter.matches(resolved):
            raise ValidationError(
                f"Path {resolved.name!r} does not match the {adapter.name} adapter file naming rules."
            )
        if not resolved.parent.is_dir():
            raise ValidationError(f"Parent directory does not exist: {resolved.parent}")
        return adapter, resolved

    # -------------------------------------------------------------- operations
    @staticmethod
    def _read_existing(path: Path) -> tuple[str | None, int | None]:
        if not path.exists():
            return None, None
        data = path.read_bytes()
        if len(data) > MAX_CONFIG_BYTES:
            raise ValidationError(f"Existing file is larger than {MAX_CONFIG_BYTES // 1024} KiB.")
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ValidationError("Existing file is not valid UTF-8.") from exc
        return text, path.stat().st_mode & 0o777

    def read(self, adapter_name: str, raw_path: str) -> tuple[Adapter, Path, str]:
        adapter, path = self.resolve(adapter_name, raw_path)
        text, _ = self._read_existing(path)
        if text is None:
            raise ToolExecutionError(f"Configuration file does not exist: {path}")
        return adapter, path, text

    def validate(self, adapter_name: str, raw_path: str, content: str | None = None) -> dict[str, Any]:
        adapter, path = self.resolve(adapter_name, raw_path)
        if content is None:
            existing, _ = self._read_existing(path)
            if existing is None:
                raise ToolExecutionError(f"Configuration file does not exist: {path}")
            text = existing
        else:
            text = content
        warnings = adapter.validate(path, text)
        return {
            "adapter": adapter.name,
            "path": str(path),
            "kind": adapter.kind(path),
            "ok": True,
            "warnings": warnings,
        }

    def test(self, adapter_name: str, raw_path: str, content: str | None = None) -> dict[str, Any]:
        adapter, path = self.resolve(adapter_name, raw_path)
        if content is None:
            existing, _ = self._read_existing(path)
            if existing is None:
                raise ToolExecutionError(f"Configuration file does not exist: {path}")
            warnings = adapter.validate(path, existing)
            ok, detail = adapter.external_test(path)
            return {"adapter": adapter.name, "path": str(path), "ok": ok, "detail": detail, "warnings": warnings}
        warnings = adapter.validate(path, content)
        ok, detail = self._test_candidate(adapter, path, content)
        return {"adapter": adapter.name, "path": str(path), "ok": ok, "detail": detail, "warnings": warnings}

    def _test_candidate(self, adapter: Adapter, target: Path, content: str) -> tuple[bool, str]:
        path, temp_name = self._make_temp(target, content, prefer_target_parent=False)
        try:
            return adapter.external_test(path)
        finally:
            try:
                os.unlink(temp_name)
            except OSError:
                pass

    def _make_temp(self, target: Path, content: str, *, prefer_target_parent: bool) -> tuple[Path, str]:
        directory: str | None = None
        if prefer_target_parent and os.access(target.parent, os.W_OK):
            directory = str(target.parent)
        fd, name = tempfile.mkstemp(prefix="linux-agent-test-", suffix=f"-{target.name}", dir=directory)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
                handle.write(content)
        except Exception:
            try:
                os.unlink(name)
            except OSError:
                pass
            raise
        return Path(name), name

    @staticmethod
    def _diff(path: Path, before: str | None, after: str) -> str:
        old_lines = (before or "").splitlines(keepends=True)
        new_lines = after.splitlines(keepends=True)
        diff = "".join(
            difflib.unified_diff(
                old_lines,
                new_lines,
                fromfile=str(path) + (" (missing)" if before is None else ""),
                tofile=str(path) + " (proposed)",
            )
        )
        return diff or "(no textual changes)"

    # ------------------------------------------------------------------ backup
    def _new_backup_id(self) -> str:
        stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
        return f"{stamp}-{time.time_ns() % 1_000_000_000:09d}"

    def _backup(self, adapter: Adapter, path: Path, current: str | None, mode: int | None, diff: str) -> str:
        backup_id = self._new_backup_id()
        directory = self.backup_dir() / adapter.name / backup_id
        directory.mkdir(parents=True, exist_ok=False)
        meta = {
            "id": backup_id,
            "adapter": adapter.name,
            "path": str(path),
            "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "had_file": current is not None,
            "mode": mode,
            "bytes": len(current.encode("utf-8")) if current is not None else 0,
            "sha256": hashlib.sha256(current.encode("utf-8")).hexdigest() if current is not None else None,
            "diff": diff,
        }
        if current is not None:
            (directory / "content").write_text(current, encoding="utf-8")
        (directory / "meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
        return backup_id

    def list_backups(self, adapter_name: str, raw_path: str | None = None) -> list[dict[str, Any]]:
        adapter = self.get(adapter_name)
        path: Path | None = None
        if raw_path:
            _, path = self.resolve(adapter_name, raw_path)
        root = self.backup_dir() / adapter.name
        items: list[dict[str, Any]] = []
        if root.is_dir():
            for directory in sorted(root.iterdir(), key=lambda item: item.name, reverse=True):
                if not directory.is_dir():
                    continue
                try:
                    validate_backup_id(directory.name)
                    meta = json.loads((directory / "meta.json").read_text(encoding="utf-8"))
                except Exception:
                    continue
                if path is not None and Path(meta.get("path", "")) != path:
                    continue
                items.append(
                    {
                        "id": meta.get("id", directory.name),
                        "adapter": meta.get("adapter", adapter.name),
                        "path": meta.get("path", ""),
                        "created_at": meta.get("created_at", ""),
                        "had_file": bool(meta.get("had_file")),
                        "bytes": int(meta.get("bytes", 0)),
                        "sha256": meta.get("sha256"),
                    }
                )
                if len(items) >= MAX_BACKUP_LIST:
                    break
        return items

    def _load_backup(self, adapter: Adapter, path: Path, backup_id: str) -> tuple[dict[str, Any], str | None]:
        backup_id = validate_backup_id(backup_id)
        directory = self.backup_dir() / adapter.name / backup_id
        if not directory.is_dir():
            raise ToolExecutionError(f"Backup {backup_id!r} was not found for adapter {adapter.name}.")
        try:
            meta = json.loads((directory / "meta.json").read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ToolExecutionError(f"Backup metadata is unreadable: {exc}") from exc
        if meta.get("adapter") != adapter.name:
            raise ValidationError("Backup belongs to a different adapter.")
        if Path(str(meta.get("path", ""))) != path:
            raise ValidationError(
                f"Backup was created for {meta.get('path')!r}, not {path}."
            )
        content: str | None = None
        if meta.get("had_file"):
            content_path = directory / "content"
            if not content_path.is_file():
                raise ToolExecutionError("Backup content file is missing.")
            try:
                content = content_path.read_text(encoding="utf-8")
            except OSError as exc:
                raise ToolExecutionError(f"Cannot read backup content: {exc}") from exc
            if hashlib.sha256(content.encode("utf-8")).hexdigest() != meta.get("sha256"):
                raise ToolExecutionError("Backup content failed its sha256 integrity check.")
        return meta, content

    def backup_diff(self, adapter_name: str, raw_path: str, backup_id: str) -> dict[str, Any]:
        adapter, path = self.resolve(adapter_name, raw_path)
        meta, backed = self._load_backup(adapter, path, backup_id)
        current, _ = self._read_existing(path)
        return {
            "backup_id": backup_id,
            "path": str(path),
            "meta": meta,
            "current_exists": current is not None,
            "diff": self._diff(path, current, backed or ""),
        }

    # ------------------------------------------------------------ apply/rollback
    def _require_runtime(self, action: str) -> Runtime:
        if self.runtime is None:
            raise ToolExecutionError("Write operation is unavailable without a runtime policy.")
        self.runtime.require_write(action)
        self.runtime.throttle_write()
        return self.runtime

    def _write_atomic(self, path: Path, content: str, mode: int | None) -> None:
        data = _text_bytes(content)
        directory = path.parent
        fd, temp_name = tempfile.mkstemp(prefix=".linux-agent-write-", suffix=f"-{path.name}", dir=str(directory))
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            os.chmod(temp_name, mode if mode is not None else 0o600)
            os.replace(temp_name, path)
        except Exception:
            try:
                os.unlink(temp_name)
            except OSError:
                pass
            raise

    def apply(
        self,
        adapter_name: str,
        raw_path: str,
        content: str,
        *,
        dry_run: bool = True,
        run_test: bool = True,
    ) -> dict[str, Any]:
        adapter, path = self.resolve(adapter_name, raw_path)
        if not isinstance(content, str):
            raise ValidationError("Field 'content' must be a string.")
        _text_bytes(content)
        warnings = adapter.validate(path, content)
        current, mode = self._read_existing(path)
        diff = self._diff(path, current, content)
        test_ok = True
        test_detail = "Test skipped by request."
        if run_test:
            test_ok, test_detail = self._test_candidate(adapter, path, content)
            if not test_ok and not dry_run:
                raise ToolExecutionError(f"Candidate failed {adapter.name} test; nothing was changed:\n{test_detail}")
        if dry_run:
            return {
                "adapter": adapter.name,
                "path": str(path),
                "dry_run": True,
                "applied": False,
                "would_create": current is None,
                "diff": diff,
                "warnings": warnings,
                "test_ok": test_ok,
                "test_detail": test_detail,
            }

        self._require_runtime(f"config_apply:{adapter.name}:{path}")
        if not test_ok:  # defensive; already raised above
            raise ToolExecutionError(f"Candidate failed {adapter.name} test:\n{test_detail}")
        backup_id = self._backup(adapter, path, current, mode, diff)
        self._write_atomic(path, content, mode)
        if run_test:
            ok, detail = adapter.external_test(path)
            if not ok:
                # Automatic rollback on post-write test failure.
                if current is None:
                    try:
                        path.unlink()
                    except OSError:
                        pass
                else:
                    self._write_atomic(path, current, mode)
                raise ToolExecutionError(
                    f"Post-write test failed for {adapter.name}; restored backup {backup_id}.\n{detail}"
                )
            test_detail = detail
        return {
            "adapter": adapter.name,
            "path": str(path),
            "dry_run": False,
            "applied": True,
            "backup_id": backup_id,
            "diff": diff,
            "warnings": warnings,
            "test_ok": True,
            "test_detail": test_detail,
        }

    def rollback(
        self,
        adapter_name: str,
        raw_path: str,
        backup_id: str,
        *,
        dry_run: bool = True,
        run_test: bool = True,
    ) -> dict[str, Any]:
        adapter, path = self.resolve(adapter_name, raw_path)
        meta, backed_content = self._load_backup(adapter, path, backup_id)
        current, mode = self._read_existing(path)
        restore_content = backed_content or ""
        if backed_content is not None:
            warnings = adapter.validate(path, restore_content)
        else:
            warnings = []
        diff = self._diff(path, current, restore_content)
        test_ok = True
        test_detail = "Test skipped by request."
        if backed_content is not None and run_test:
            test_ok, test_detail = self._test_candidate(adapter, path, restore_content)
            if not test_ok and not dry_run:
                raise ToolExecutionError(
                    f"Backup content failed {adapter.name} test; nothing was changed:\n{test_detail}"
                )
        if dry_run:
            return {
                "adapter": adapter.name,
                "path": str(path),
                "backup_id": backup_id,
                "dry_run": True,
                "rolled_back": False,
                "would_delete": backed_content is None,
                "diff": diff,
                "warnings": warnings,
                "test_ok": test_ok,
                "test_detail": test_detail,
            }
        self._require_runtime(f"config_rollback:{adapter.name}:{path}")
        if not test_ok:
            raise ToolExecutionError(f"Backup content failed {adapter.name} test:\n{test_detail}")
        safety_id = self._backup(adapter, path, current, mode, diff)
        if backed_content is None:
            if current is not None:
                try:
                    path.unlink()
                except OSError as exc:
                    raise ToolExecutionError(f"Could not remove {path}: {exc}") from exc
            return {
                "adapter": adapter.name,
                "path": str(path),
                "backup_id": backup_id,
                "safety_backup_id": safety_id,
                "dry_run": False,
                "rolled_back": True,
                "deleted": True,
                "diff": diff,
                "warnings": warnings,
                "test_ok": True,
                "test_detail": "File removed (it did not exist when the backup was taken).",
            }
        restore_mode = meta.get("mode") if isinstance(meta.get("mode"), int) else mode
        self._write_atomic(path, restore_content, restore_mode)
        if run_test:
            ok, detail = adapter.external_test(path)
            if not ok:
                # Restore the pre-rollback state on failure.
                if current is None:
                    try:
                        path.unlink()
                    except OSError:
                        pass
                else:
                    self._write_atomic(path, current, mode)
                raise ToolExecutionError(
                    f"Post-rollback test failed; restored pre-rollback state (safety backup {safety_id}).\n{detail}"
                )
            test_detail = detail
        return {
            "adapter": adapter.name,
            "path": str(path),
            "backup_id": backup_id,
            "safety_backup_id": safety_id,
            "dry_run": False,
            "rolled_back": True,
            "deleted": False,
            "diff": diff,
            "warnings": warnings,
            "test_ok": True,
            "test_detail": test_detail,
        }

    # --------------------------------------------------------------- inventory
    def describe(self) -> list[dict[str, Any]]:
        return [
            {
                "name": adapter.name,
                "title": adapter.title,
                "description": adapter.description,
                "roots": [str(item) for item in self.roots_for(adapter)],
                "backup_dir": str(self.backup_dir() / adapter.name),
            }
            for adapter in self.adapters.values()
        ]


def format_result(result: dict[str, Any]) -> str:
    """Render a registry result for MCP output with secrets redacted."""
    lines: list[str] = []
    adapter = result.get("adapter", "?")
    path = result.get("path", "?")
    if result.get("dry_run") is not None:
        prefix = "DRY RUN" if result.get("dry_run") else ("APPLIED" if result.get("applied") else "ROLLED BACK")
        lines.append(f"{prefix}: {adapter} :: {path}")
        if result.get("backup_id"):
            lines.append(f"Backup id: {result['backup_id']}")
        if result.get("safety_backup_id"):
            lines.append(f"Safety backup id: {result['safety_backup_id']}")
        if result.get("would_create"):
            lines.append("File does not exist yet; apply would create it.")
        if result.get("would_delete") or result.get("deleted"):
            lines.append("Rollback removes the file because it did not exist at backup time.")
        lines.append(f"Test: {'passed' if result.get('test_ok') else 'FAILED'} — {result.get('test_detail', '')}")
    for warning in result.get("warnings") or []:
        lines.append(f"Warning: {warning}")
    if result.get("detail"):
        lines.append(f"Test detail: {result['detail']}")
    if result.get("diff"):
        lines.append("")
        lines.append("Diff:")
        lines.append(result["diff"])
    return redact_secrets(truncate_bytes("\n".join(lines), 24000))


def format_validation(result: dict[str, Any]) -> str:
    lines = [f"OK: {result['adapter']} validator passed for {result['path']} ({result['kind']})."]
    for warning in result.get("warnings") or []:
        lines.append(f"Warning: {warning}")
    return redact_secrets("\n".join(lines))
