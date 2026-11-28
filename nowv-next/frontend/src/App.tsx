import { useEffect, useState, type FormEvent } from 'react'
import MessagingWorkspace from './MessagingWorkspace'

type AuthMode = 'login' | 'register'

type CurrentUser = {
  username: string | null
  display_name: string
  preferred_lang: string
}

const LANGUAGES = [
  'English',
  'Hausa',
  'Yoruba',
  'Igbo',
  'Mandarin Chinese',
  'Nigerian Pidgin',
  'Fulfulde',
  'Kanuri',
  'French',
  'Arabic',
  'Swahili',
  'Spanish',
]

function getApiError(data: unknown, fallback: string): string {
  if (data && typeof data === 'object' && 'detail' in data) {
    const detail = (data as { detail: unknown }).detail
    if (typeof detail === 'string') return detail
    if (Array.isArray(detail)) {
      return detail
        .map((item) =>
          item && typeof item === 'object' && 'msg' in item
            ? String(item.msg)
            : 'Please check your information.',
        )
        .join(' ')
    }
  }
  return fallback
}

async function apiRequest<T>(
  path: string,
  options: RequestInit = {},
): Promise<T> {
  const response = await fetch(path, {
    ...options,
    credentials: 'include',
    headers: {
      ...(options.body && !(options.body instanceof FormData)
        ? { 'Content-Type': 'application/json' }
        : {}),
      ...options.headers,
    },
  })

  const data: unknown = await response.json().catch(() => null)

  if (!response.ok) {
    throw new Error(getApiError(data, 'The request could not be completed.'))
  }

  return data as T
}

function App() {
  const [mode, setMode] = useState<AuthMode>('login')
  const [identifier, setIdentifier] = useState('')
  const [email, setEmail] = useState('')
  const [showResend, setShowResend] = useState(false)
  const [username, setUsername] = useState('')
  const [displayName, setDisplayName] = useState('')
  const [preferredLang, setPreferredLang] = useState('English')
  const [password, setPassword] = useState('')
  const [confirmPassword, setConfirmPassword] = useState('')
  const [showPassword, setShowPassword] = useState(false)
  const [message, setMessage] = useState('')
  const [messageType, setMessageType] = useState<'error' | 'success'>('error')
  const [isSubmitting, setIsSubmitting] = useState(false)
  const [currentUser, setCurrentUser] = useState<CurrentUser | null>(null)
  const [isCheckingSession, setIsCheckingSession] = useState(true)
  const [workspaceMessage, setWorkspaceMessage] = useState('')

  useEffect(() => {
    let active = true

    async function restoreSession() {
      try {
        const data = await apiRequest<{ user: CurrentUser }>('/api/v1/auth/me')
        if (active && data.user) setCurrentUser(data.user)
      } catch {
        // No active session; leave the login screen available.
      } finally {
        if (active) setIsCheckingSession(false)
      }
    }

    void restoreSession()
    return () => {
      active = false
    }
  }, [])

  useEffect(() => {
    const hash = window.location.hash
    if (!hash.startsWith('#verify-email?')) return

    const token = new URLSearchParams(
      hash.slice(hash.indexOf('?') + 1),
    ).get('token')

    window.history.replaceState(
      null,
      '',
      window.location.pathname + window.location.search,
    )

    async function verifyEmail() {
      if (!token) {
        setMessageType('error')
        setMessage('This verification link is invalid or incomplete.')
        return
      }

      setIsSubmitting(true)
      try {
        await apiRequest('/api/v1/auth/verify-email', {
          method: 'POST',
          body: JSON.stringify({ token }),
        })
        setMode('login')
        setShowResend(false)
        setMessageType('success')
        setMessage('Your email has been verified. You can now log in.')
      } catch (error) {
        setMessageType('error')
        setMessage(
          error instanceof Error ? error.message : 'Email verification failed.',
        )
      } finally {
        setIsSubmitting(false)
      }
    }

    void verifyEmail()
  }, [])

  function showError(error: unknown, fallback: string) {
    setMessageType('error')
    setMessage(error instanceof Error ? error.message : fallback)
  }

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (isSubmitting) return

    setMessage('')
    setIsSubmitting(true)

    try {
      if (mode === 'register') {
        if (password !== confirmPassword) {
          throw new Error('Your passwords do not match.')
        }

        await apiRequest('/api/v1/auth/register', {
          method: 'POST',
          body: JSON.stringify({
            username: username.trim(),
            email: email.trim(),
            display_name: displayName.trim(),
            preferred_lang: preferredLang,
            password,
          }),
        })

        setShowResend(true)
        setMessageType('success')
        setMessage(
          'Your account has been created. Check your email for the verification link before logging in.',
        )
      } else {
        const data = await apiRequest<{ user: CurrentUser }>(
          '/api/v1/auth/login',
          {
            method: 'POST',
            body: JSON.stringify({
              identifier: identifier.trim(),
              password,
            }),
          },
        )

        setCurrentUser(data.user)
        setWorkspaceMessage('')
      }
    } catch (error) {
      showError(error, 'Unable to complete the request.')

      if (
        mode === 'login' &&
        error instanceof Error &&
        error.message.toLowerCase().includes('verify your email')
      ) {
        setShowResend(true)
        if (identifier.includes('@')) setEmail(identifier.trim())
      }
    } finally {
      setIsSubmitting(false)
    }
  }

  async function resendVerification() {
    if (isSubmitting || !email.trim()) return

    setIsSubmitting(true)
    setMessage('')

    try {
      await apiRequest('/api/v1/auth/resend-verification', {
        method: 'POST',
        body: JSON.stringify({ email: email.trim() }),
      })
      setMessageType('success')
      setMessage('If the account requires verification, a new email will be sent.')
    } catch (error) {
      showError(error, 'Unable to resend the verification email.')
    } finally {
      setIsSubmitting(false)
    }
  }

  async function handleLogout() {
    if (isSubmitting) return

    setIsSubmitting(true)
    setWorkspaceMessage('')

    try {
      await apiRequest('/api/v1/auth/logout', { method: 'POST' })
      setCurrentUser(null)
      setPassword('')
      setIdentifier('')
      setMessageType('success')
      setMessage('You have been logged out.')
    } catch (error) {
      setWorkspaceMessage(
        error instanceof Error ? error.message : 'Unable to log out.',
      )
    } finally {
      setIsSubmitting(false)
    }
  }

  if (isCheckingSession) {
    return (
      <main className="flex min-h-screen items-center justify-center bg-[#f8f8f8]">
        <div className="text-center">
          <img
            src="/nowv-symbol.jpeg"
            alt="NowV"
            className="mx-auto h-14 w-14 object-contain"
          />
          <p className="mt-4 text-sm text-gray-500">Loading NowV...</p>
        </div>
      </main>
    )
  }

  if (currentUser) {
    return (
      <MessagingWorkspace
        currentUser={currentUser}
        onLogout={() => void handleLogout()}
        isSubmitting={isSubmitting}
        workspaceMessage={workspaceMessage}
        onUpdateCurrentUser={setCurrentUser}
      />
    )
  }

  return (
    <main className="flex min-h-screen items-center justify-center bg-[#f7f7f5] px-4 py-10">
      <section className="w-full max-w-md rounded-3xl border border-gray-100 bg-white p-7 shadow-xl shadow-black/5 sm:p-9">
        <div className="mb-8 text-center">
          <img
            src="/nowv-logo.png"
            alt="NowV"
            className="mx-auto h-14 w-auto object-contain"
          />
          <p className="mt-5 text-xs font-bold uppercase tracking-[0.2em] text-[#E76B19]">
            Communication without boundaries
          </p>
          <h1 className="mt-3 text-2xl font-bold tracking-tight text-gray-900">
            {mode === 'login' ? 'Welcome back' : 'Create your NowV account'}
          </h1>
          <p className="mt-2 text-sm leading-6 text-gray-500">
            {mode === 'login'
              ? 'Sign in to connect with your people.'
              : 'Create your account and start connecting.'}
          </p>
        </div>

        <div className="mb-6 grid grid-cols-2 rounded-xl bg-gray-100 p-1">
          <button
            type="button"
            onClick={() => {
              setMode('login')
              setMessage('')
            }}
            className={`rounded-lg py-2.5 text-sm font-semibold transition ${
              mode === 'login'
                ? 'bg-white text-gray-900 shadow-sm'
                : 'text-gray-500 hover:text-gray-800'
            }`}
          >
            Log in
          </button>
          <button
            type="button"
            onClick={() => {
              setMode('register')
              setMessage('')
            }}
            className={`rounded-lg py-2.5 text-sm font-semibold transition ${
              mode === 'register'
                ? 'bg-white text-gray-900 shadow-sm'
                : 'text-gray-500 hover:text-gray-800'
            }`}
          >
            Sign up
          </button>
        </div>

        {message && (
          <div
            role="alert"
            className={`mb-5 rounded-xl border px-4 py-3 text-sm leading-6 ${
              messageType === 'success'
                ? 'border-green-200 bg-green-50 text-green-800'
                : 'border-red-200 bg-red-50 text-red-700'
            }`}
          >
            {message}
          </div>
        )}

        <form onSubmit={handleSubmit} className="space-y-4">
          {mode === 'register' ? (
            <>
              <div>
                <label className="mb-1.5 block text-sm font-medium text-gray-700">
                  Username
                </label>
                <input
                  required
                  minLength={3}
                  maxLength={24}
                  autoComplete="username"
                  value={username}
                  onChange={(event) => setUsername(event.target.value)}
                  placeholder="Choose a username"
                  className="w-full rounded-xl border border-gray-200 px-4 py-3 text-sm outline-none transition focus:border-[#F47721] focus:ring-4 focus:ring-[#F47721]/10"
                />
              </div>

              <div>
                <label className="mb-1.5 block text-sm font-medium text-gray-700">
                  Display name
                </label>
                <input
                  required
                  minLength={2}
                  maxLength={40}
                  autoComplete="name"
                  value={displayName}
                  onChange={(event) => setDisplayName(event.target.value)}
                  placeholder="Your name"
                  className="w-full rounded-xl border border-gray-200 px-4 py-3 text-sm outline-none transition focus:border-[#F47721] focus:ring-4 focus:ring-[#F47721]/10"
                />
              </div>

              <div>
                <label className="mb-1.5 block text-sm font-medium text-gray-700">
                  Email address
                </label>
                <input
                  required
                  type="email"
                  autoComplete="email"
                  value={email}
                  onChange={(event) => setEmail(event.target.value)}
                  placeholder="you@example.com"
                  className="w-full rounded-xl border border-gray-200 px-4 py-3 text-sm outline-none transition focus:border-[#F47721] focus:ring-4 focus:ring-[#F47721]/10"
                />
              </div>

              <div>
                <label className="mb-1.5 block text-sm font-medium text-gray-700">
                  Preferred language
                </label>
                <select
                  value={preferredLang}
                  onChange={(event) => setPreferredLang(event.target.value)}
                  className="w-full rounded-xl border border-gray-200 bg-white px-4 py-3 text-sm outline-none focus:border-[#F47721] focus:ring-4 focus:ring-[#F47721]/10"
                >
                  {LANGUAGES.map((language) => (
                    <option key={language} value={language}>
                      {language}
                    </option>
                  ))}
                </select>
              </div>
            </>
          ) : (
            <div>
              <label className="mb-1.5 block text-sm font-medium text-gray-700">
                Username or email
              </label>
              <input
                required
                autoComplete="username"
                value={identifier}
                onChange={(event) => setIdentifier(event.target.value)}
                placeholder="Enter your username or email"
                className="w-full rounded-xl border border-gray-200 px-4 py-3 text-sm outline-none transition focus:border-[#F47721] focus:ring-4 focus:ring-[#F47721]/10"
              />
            </div>
          )}

          <div>
            <label className="mb-1.5 block text-sm font-medium text-gray-700">
              Password
            </label>
            <div className="flex overflow-hidden rounded-xl border border-gray-200 focus-within:border-[#F47721] focus-within:ring-4 focus-within:ring-[#F47721]/10">
              <input
                required
                minLength={mode === 'register' ? 8 : 1}
                maxLength={128}
                type={showPassword ? 'text' : 'password'}
                autoComplete={
                  mode === 'login' ? 'current-password' : 'new-password'
                }
                value={password}
                onChange={(event) => setPassword(event.target.value)}
                placeholder="Enter your password"
                className="min-w-0 flex-1 px-4 py-3 text-sm outline-none"
              />
              <button
                type="button"
                onClick={() => setShowPassword((value) => !value)}
                className="px-4 text-xs font-semibold text-gray-500 hover:text-gray-900"
              >
                {showPassword ? 'Hide' : 'Show'}
              </button>
            </div>
          </div>

          {mode === 'register' && (
            <div>
              <label className="mb-1.5 block text-sm font-medium text-gray-700">
                Confirm password
              </label>
              <input
                required
                minLength={8}
                maxLength={128}
                type={showPassword ? 'text' : 'password'}
                autoComplete="new-password"
                value={confirmPassword}
                onChange={(event) => setConfirmPassword(event.target.value)}
                placeholder="Enter your password again"
                className="w-full rounded-xl border border-gray-200 px-4 py-3 text-sm outline-none transition focus:border-[#F47721] focus:ring-4 focus:ring-[#F47721]/10"
              />
            </div>
          )}

          <button
            type="submit"
            disabled={isSubmitting}
            className="flex w-full items-center justify-center rounded-xl bg-[#F47721] px-5 py-3.5 text-sm font-bold text-white transition hover:bg-[#e76b19] disabled:cursor-not-allowed disabled:opacity-60"
          >
            {isSubmitting
              ? 'Please wait...'
              : mode === 'login'
                ? 'Log in to NowV'
                : 'Create account'}
          </button>
        </form>

        {showResend && (
          <div className="mt-6 rounded-xl border border-orange-100 bg-orange-50 p-4">
            <p className="text-sm font-semibold text-gray-800">
              Need another verification email?
            </p>
            <label className="mb-1.5 mt-3 block text-xs font-medium text-gray-600">
              Email address
            </label>
            <input
              type="email"
              value={email}
              onChange={(event) => setEmail(event.target.value)}
              placeholder="Your registered email"
              className="w-full rounded-lg border border-orange-200 bg-white px-3 py-2.5 text-sm outline-none focus:border-[#F47721]"
            />
            <button
              type="button"
              onClick={() => void resendVerification()}
              disabled={isSubmitting || !email.trim()}
              className="mt-3 w-full rounded-lg bg-gray-900 px-4 py-2.5 text-sm font-semibold text-white transition hover:bg-gray-700 disabled:opacity-50"
            >
              Resend verification email
            </button>
          </div>
        )}

        <p className="mt-8 text-center text-xs leading-5 text-gray-400">
          NowV · Trade with Confidence. Connect with Confidence.
        </p>
      </section>
    </main>
  )
}

export default App
