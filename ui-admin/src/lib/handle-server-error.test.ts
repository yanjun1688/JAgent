import { beforeEach, describe, expect, it, vi } from 'vitest'
import { handleServerError } from './handle-server-error'
import { ApiError } from './jagent'

const toastError = vi.hoisted(() => vi.fn())

vi.mock('sonner', () => ({
  toast: {
    error: toastError,
  },
}))

beforeEach(() => {
  vi.mocked(toastError).mockClear()
})

describe('handleServerError', () => {
  it('shows a generic message when the error is not recognised', () => {
    handleServerError(new Error('network'))

    expect(toastError).toHaveBeenCalledWith('Something went wrong!')
  })

  it('maps a plain object with status 204 to the no-content message', () => {
    handleServerError({ status: 204 })

    expect(toastError).toHaveBeenCalledWith('No content.')
  })

  it('prefers the ApiError message when present', () => {
    handleServerError(new ApiError('Validation failed', 422))

    expect(toastError).toHaveBeenCalledWith('Validation failed')
  })

  it('falls back to the generic message when ApiError message is empty', () => {
    handleServerError(new ApiError('   ', 400))

    expect(toastError).toHaveBeenCalledWith('Something went wrong!')
  })
})
