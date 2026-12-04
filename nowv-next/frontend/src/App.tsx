import { lazy, Suspense, useEffect, useState, type FormEvent } from 'react'

const MessagingWorkspace = lazy(() => import('./MessagingWorkspace'))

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
      try {
        window.sessionStorage.removeItem('nowv:workspace:v1')
      } catch {
        // Logout should not depend on browser storage availability.
      }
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
      <Suspense
        fallback={
          <main className="flex min-h-screen items-center justify-center bg-[#f8f8f8]">
            <div className="text-center">
              <img
                src="/nowv-symbol.jpeg"
                alt="NowV"
                className="mx-auto h-14 w-14 object-contain"
              />
              <p className="mt-4 text-sm text-gray-500">Loading your workspace...</p>
            </div>
          </main>
        }
      >
        <MessagingWorkspace
          currentUser={currentUser}
          onLogout={() => void handleLogout()}
          isSubmitting={isSubmitting}
          workspaceMessage={workspaceMessage}
          onUpdateCurrentUser={setCurrentUser}
        />
      </Suspense>
    )
  }

  return (
    <main className="relative min-h-screen overflow-x-hidden bg-[#08090b] text-white">
      <div
        aria-hidden="true"
        className="pointer-events-none absolute inset-0 bg-[radial-gradient(ellipse_at_12%_12%,rgba(244,119,33,0.10),transparent_38%),radial-gradient(ellipse_at_88%_82%,rgba(244,119,33,0.07),transparent_42%)]"
      />
      <div className="relative mx-auto grid min-h-screen w-full max-w-[1600px] grid-cols-1 lg:grid-cols-[minmax(430px,0.92fr)_minmax(0,1.08fr)]">
      <section className="relative z-10 flex min-h-screen flex-col justify-center px-6 py-10 sm:px-10 lg:px-14 xl:px-20">
        <div className="mx-auto w-full max-w-[470px]">
        <div className="mb-9 text-left">
          <img
            src="/nowv-logo.png"
            alt="NowV"
            className="h-10 w-auto max-w-[160px] object-contain"
          />
          <p className="mt-3 text-[10px] font-bold uppercase tracking-[0.2em] text-[#F59A62]">
            Communication without boundaries
          </p>
          <h1 className="mt-3 text-3xl font-bold tracking-tight text-white sm:text-[2.1rem]">
            {mode === 'login' ? 'Welcome back' : 'Create your NowV account'}
          </h1>
          <p className="mt-2 text-sm leading-6 text-gray-400">
            {mode === 'login'
              ? 'Sign in to continue to NowV.'
              : 'Create your account and start connecting.'}
          </p>
        </div>

        <div className="mb-7 grid grid-cols-2 rounded-xl border border-white/10 bg-white/[0.04] p-1">
          <button
            type="button"
            onClick={() => {
              setMode('login')
              setMessage('')
            }}
            className={`rounded-lg py-2.5 text-sm font-semibold transition ${
              mode === 'login'
                ? 'bg-[#F47721] text-[#111318] shadow-sm'
                : 'text-gray-400 hover:text-white'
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
                ? 'bg-[#F47721] text-[#111318] shadow-sm'
                : 'text-gray-400 hover:text-white'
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
                ? 'border-emerald-500/30 bg-emerald-500/10 text-emerald-200'
                : 'border-rose-500/30 bg-rose-500/10 text-rose-200'
            }`}
          >
            {message}
          </div>
        )}

        <form onSubmit={handleSubmit} className="space-y-4">
          {mode === 'register' ? (
            <>
              <div>
                <label className="mb-1.5 block text-sm font-medium text-gray-300">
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
                  className="w-full rounded-xl border border-white/10 bg-[#15171b] px-4 py-3.5 text-sm text-white outline-none transition placeholder:text-gray-500 focus:border-[#F47721] focus:ring-4 focus:ring-[#F47721]/15"
                />
              </div>

              <div>
                <label className="mb-1.5 block text-sm font-medium text-gray-300">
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
                  className="w-full rounded-xl border border-white/10 bg-[#15171b] px-4 py-3.5 text-sm text-white outline-none transition placeholder:text-gray-500 focus:border-[#F47721] focus:ring-4 focus:ring-[#F47721]/15"
                />
              </div>

              <div>
                <label className="mb-1.5 block text-sm font-medium text-gray-300">
                  Email address
                </label>
                <input
                  required
                  type="email"
                  autoComplete="email"
                  value={email}
                  onChange={(event) => setEmail(event.target.value)}
                  placeholder="you@example.com"
                  className="w-full rounded-xl border border-white/10 bg-[#15171b] px-4 py-3.5 text-sm text-white outline-none transition placeholder:text-gray-500 focus:border-[#F47721] focus:ring-4 focus:ring-[#F47721]/15"
                />
              </div>

              <div>
                <label className="mb-1.5 block text-sm font-medium text-gray-300">
                  Preferred language
                </label>
                <select
                  value={preferredLang}
                  onChange={(event) => setPreferredLang(event.target.value)}
                  className="w-full rounded-xl border border-white/10 bg-[#15171b] px-4 py-3.5 text-sm text-white outline-none focus:border-[#F47721] focus:ring-4 focus:ring-[#F47721]/15"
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
              <label className="mb-1.5 block text-sm font-medium text-gray-300">
                Username or email
              </label>
              <input
                required
                autoComplete="username"
                value={identifier}
                onChange={(event) => setIdentifier(event.target.value)}
                placeholder="Enter your username or email"
                className="w-full rounded-xl border border-white/10 bg-[#15171b] px-4 py-3.5 text-sm text-white outline-none transition placeholder:text-gray-500 focus:border-[#F47721] focus:ring-4 focus:ring-[#F47721]/15"
              />
            </div>
          )}

          <div>
            <label className="mb-1.5 block text-sm font-medium text-gray-300">
              Password
            </label>
            <div className="flex overflow-hidden rounded-xl border border-white/10 bg-[#15171b] focus-within:border-[#F47721] focus-within:ring-4 focus-within:ring-[#F47721]/15">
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
                className="min-w-0 flex-1 bg-transparent px-4 py-3.5 text-sm text-white outline-none placeholder:text-gray-500"
              />
              <button
                type="button"
                onClick={() => setShowPassword((value) => !value)}
                className="px-4 text-xs font-semibold text-gray-400 transition hover:text-white"
              >
                {showPassword ? 'Hide' : 'Show'}
              </button>
            </div>
          </div>

          {mode === 'register' && (
            <div>
              <label className="mb-1.5 block text-sm font-medium text-gray-300">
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
                className="w-full rounded-xl border border-white/10 bg-[#15171b] px-4 py-3.5 text-sm text-white outline-none transition placeholder:text-gray-500 focus:border-[#F47721] focus:ring-4 focus:ring-[#F47721]/15"
              />
            </div>
          )}

          <button
            type="submit"
            disabled={isSubmitting}
            className="flex w-full items-center justify-center rounded-xl bg-gradient-to-r from-[#F47721] to-[#ff5b16] px-5 py-4 text-sm font-bold text-[#111318] shadow-[0_10px_30px_rgba(244,119,33,0.18)] transition hover:brightness-110 disabled:cursor-not-allowed disabled:opacity-60"
          >
            {isSubmitting
              ? 'Please wait...'
              : mode === 'login'
                ? 'Log in to NowV'
                : 'Create account'}
          </button>
        </form>

        {showResend && (
          <div className="mt-6 rounded-xl border border-orange-500/25 bg-orange-500/10 p-4">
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
              className="w-full rounded-lg border border-white/10 bg-[#15171b] px-3 py-2.5 text-sm text-white outline-none placeholder:text-gray-500 focus:border-[#F47721]"
            />
            <button
              type="button"
              onClick={() => void resendVerification()}
              disabled={isSubmitting || !email.trim()}
              className="mt-3 w-full rounded-lg bg-[#F47721] px-4 py-2.5 text-sm font-semibold text-[#111318] transition hover:bg-[#e76b19] disabled:opacity-50"
            >
              Resend verification email
            </button>
          </div>
        )}

        <p className="mt-8 text-left text-xs leading-5 text-gray-500">
          NowV · Trade with Confidence. Connect with Confidence.
        </p>
        </div>
      </section>
      <aside className="relative hidden min-h-screen overflow-hidden border-l border-white/[0.06] bg-[#0b0d10] px-10 py-16 lg:flex lg:flex-col lg:justify-center xl:px-16">
        <div
          aria-hidden="true"
          className="pointer-events-none absolute -right-48 top-1/2 h-[560px] w-[560px] -translate-y-1/2 rounded-full border border-[#F47721]/25 bg-[radial-gradient(circle_at_45%_45%,rgba(244,119,33,0.16),rgba(12,14,18,0.04)_58%,transparent_72%)] shadow-[0_0_110px_rgba(244,119,33,0.10)]"
        >
          <div className="absolute inset-[12%] rounded-full border border-[#F47721]/20" />
          <div className="absolute inset-[27%] rounded-full border border-[#F47721]/15" />
          <div className="absolute inset-x-[-8%] top-[35%] h-[30%] rotate-[-22deg] rounded-[50%] border border-[#F47721]/25" />
          <div className="absolute inset-x-[-8%] top-[35%] h-[30%] rotate-[58deg] rounded-[50%] border border-[#F47721]/20" />
          <span className="absolute left-[24%] top-[29%] h-2.5 w-2.5 rounded-full bg-[#ff7a24] shadow-[0_0_18px_5px_rgba(244,119,33,0.55)]" />
          <span className="absolute left-[61%] top-[20%] h-2 w-2 rounded-full bg-[#ff7a24] shadow-[0_0_16px_4px_rgba(244,119,33,0.5)]" />
          <span className="absolute left-[49%] top-[68%] h-2.5 w-2.5 rounded-full bg-[#ff7a24] shadow-[0_0_18px_5px_rgba(244,119,33,0.5)]" />
        </div>
        <div className="relative z-10 mx-auto w-full max-w-[590px]">
          <p className="mb-5 inline-flex items-center gap-2 rounded-full border border-white/10 bg-white/[0.04] px-4 py-2 text-[11px] font-bold uppercase tracking-[0.18em] text-gray-300">
            <span className="h-2 w-2 rounded-full bg-[#F47721] shadow-[0_0_10px_rgba(244,119,33,0.8)]" />
            Global marketplace · Built for connection
          </p>
          <h2 className="max-w-xl text-5xl font-extrabold leading-[1.08] tracking-tight text-white xl:text-6xl">
            Global <span className="text-[#F47721]">Trade.</span>
            <br />Made Simple.
          </h2>
          <p className="mt-6 max-w-lg text-base leading-8 text-gray-400 xl:text-lg">
            Discover products, connect with suppliers and build trusted trading relationships across borders — all in one place.
          </p>
          <div className="mt-12 grid max-w-xl grid-cols-2 gap-3">
            {[
              ['01', 'Product discovery', 'Explore marketplace listings'],
              ['02', 'Verified sellers', 'Connect with reviewed sellers'],
              ['03', 'Direct messaging', 'Talk with suppliers'],
              ['04', 'Global connections', 'Communicate across languages'],
            ].map(([number, title, description]) => (
              <div key={number} className="rounded-2xl border border-white/[0.08] bg-white/[0.035] p-4">
                <span className="text-xs font-bold tracking-[0.16em] text-[#F47721]">{number}</span>
                <p className="mt-3 text-sm font-semibold text-white">{title}</p>
                <p className="mt-1 text-xs leading-5 text-gray-500">{description}</p>
              </div>
            ))}
          </div>
        </div>
      </aside>
      </div>
    </main>
  )
}

export default App
