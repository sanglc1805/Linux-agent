import { ApiError } from './api'

export function errorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.status === 401) {
      return 'The launch token is missing or was rejected. Open the URL printed by the local backend (with #token=…) or start the desktop app again.'
    }
    return error.message
  }
  return error instanceof Error ? error.message : String(error)
}
