import { useCallback, useEffect, useState, type FormEvent } from 'react'
import SellerProductDashboard from './SellerProductDashboard'

type SellerApplication = {
  user_id: string
  seller_type: 'individual' | 'company'
  shop_name: string
  shop_description: string | null
  legal_name: string
  company_registration_number: string | null
  country: string
  city: string | null
  business_address: string | null
  contact_email: string | null
  contact_phone: string | null
  website_url: string | null
  status: 'pending' | 'approved' | 'rejected'
  rejection_reason: string | null
  created_at: string
  updated_at: string
  reviewer_notes?: string | null
  reviewed_by?: string | null
  reviewed_at?: string | null
}

type ApplicationForm = {
  seller_type: 'individual' | 'company'
  shop_name: string
  shop_description: string
  legal_name: string
  company_registration_number: string
  country: string
  city: string
  business_address: string
  contact_email: string
  contact_phone: string
  website_url: string
}

const emptyForm: ApplicationForm = {
  seller_type: 'individual',
  shop_name: '',
  shop_description: '',
  legal_name: '',
  company_registration_number: '',
  country: '',
  city: '',
  business_address: '',
  contact_email: '',
  contact_phone: '',
  website_url: '',
}

async function marketplaceRequest<T>(
  path: string,
  init: RequestInit = {},
): Promise<T> {
  const headers = new Headers(init.headers)
  if (init.body && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json')
  }

  const response = await fetch(path, {
    ...init,
    headers,
    credentials: 'include',
  })

  const data: unknown = await response.json().catch(() => null)

  if (!response.ok) {
    let message = 'The request could not be completed. Please try again.'
    if (data && typeof data === 'object' && 'detail' in data) {
      const detail = (data as { detail: unknown }).detail
      if (typeof detail === 'string') message = detail
      else if (Array.isArray(detail)) {
        message = detail.map((item) =>
          item && typeof item === 'object' && 'msg' in item
            ? String(item.msg)
            : 'Please check your information.',
        ).join(' ')
      }
    }
    throw new Error(message)
  }

  return data as T
}

function Field({
  label,
  value,
  onChange,
  required = false,
  type = 'text',
  maxLength,
  placeholder,
}: {
  label: string
  value: string
  onChange: (value: string) => void
  required?: boolean
  type?: string
  maxLength?: number
  placeholder?: string
}) {
  return (
    <label className="block">
      <span className="text-xs font-semibold text-gray-600">{label}{required ? ' *' : ''}</span>
      <input
        type={type}
        required={required}
        maxLength={maxLength}
        value={value}
        placeholder={placeholder}
        onChange={(event) => onChange(event.target.value)}
        className="mt-2 w-full rounded-xl border border-gray-200 bg-white px-3 py-3 text-base outline-none transition focus:border-[#075E46] focus:ring-2 focus:ring-green-100 sm:text-sm"
      />
    </label>
  )
}

function StatusPill({ status }: { status: SellerApplication['status'] }) {
  const styles = {
    pending: 'bg-amber-50 text-amber-800',
    approved: 'bg-green-50 text-green-800',
    rejected: 'bg-red-50 text-red-700',
  }
  const labels = {
    pending: 'Under review',
    approved: 'Verified seller',
    rejected: 'Changes required',
  }

  return (
    <span className={`inline-flex rounded-full px-3 py-1 text-xs font-semibold ${styles[status]}`}>
      {labels[status]}
    </span>
  )
}

function ApplicationDetails({ application }: { application: SellerApplication }) {
  const rows = [
    ['Shop name', application.shop_name],
    ['Seller type', application.seller_type],
    ['Legal name', application.legal_name],
    ['Country', application.country],
    ['City', application.city],
    ['Company registration', application.company_registration_number],
    ['Contact email', application.contact_email],
    ['Contact phone', application.contact_phone],
    ['Website', application.website_url],
    ['Business address', application.business_address],
    ['Description', application.shop_description],
  ].filter((row): row is [string, string] => Boolean(row[1]))

  return (
    <dl className="mt-5 grid gap-4 sm:grid-cols-2">
      {rows.map(([label, value]) => (
        <div key={label} className="min-w-0">
          <dt className="text-xs text-gray-400">{label}</dt>
          <dd className="mt-1 break-words text-sm font-medium text-gray-800">{value}</dd>
        </div>
      ))}
    </dl>
  )
}

function ReviewerQueue() {
  const [applications, setApplications] = useState<SellerApplication[]>([])
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const [accessDenied, setAccessDenied] = useState(false)
  const [expanded, setExpanded] = useState(false)
  const [reasons, setReasons] = useState<Record<string, string>>({})
  const [notes, setNotes] = useState<Record<string, string>>({})
  const [actionId, setActionId] = useState('')

  const loadQueue = useCallback(async () => {
    setLoading(true)
    setError('')
    setAccessDenied(false)

    try {
      const data = await marketplaceRequest<{ applications: SellerApplication[] }>(
        '/api/v1/marketplace/review/applications?limit=50',
      )
      setApplications(data.applications)
      setExpanded(true)
    } catch (err) {
      const message = err instanceof Error ? err.message : 'Unable to load applications.'
      if (message.toLowerCase().includes('reviewer')) {
        setAccessDenied(true)
      }
      setError(message)
    } finally {
      setLoading(false)
    }
  }, [])

  async function review(application: SellerApplication, decision: 'approve' | 'reject') {
    const reason = reasons[application.user_id]?.trim() ?? ''
    if (decision === 'reject' && !reason) {
      setError('Enter a rejection reason before rejecting this application.')
      return
    }

    setActionId(`${application.user_id}:${decision}`)
    setError('')

    try {
      await marketplaceRequest(
        `/api/v1/marketplace/review/applications/${encodeURIComponent(application.user_id)}/${decision}`,
        {
          method: 'POST',
          body: JSON.stringify({
            ...(decision === 'reject' ? { rejection_reason: reason } : {}),
            reviewer_notes: notes[application.user_id]?.trim() || null,
          }),
        },
      )
      await loadQueue()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'The review action failed.')
    } finally {
      setActionId('')
    }
  }

  return (
    <section className="mt-8 border-t border-gray-200 pt-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h3 className="font-bold text-gray-900">Seller review</h3>
          <p className="mt-1 text-xs text-gray-500">For authorized NowV marketplace reviewers</p>
        </div>
        <button
          type="button"
          onClick={() => expanded ? setExpanded(false) : void loadQueue()}
          className="rounded-xl border border-gray-200 px-4 py-2 text-xs font-semibold text-gray-700 hover:bg-gray-50"
        >
          {loading ? 'Loading...' : expanded ? 'Hide queue' : 'Open reviewer queue'}
        </button>
      </div>

      {error && <p role="alert" className="mt-4 text-sm text-red-600">{error}</p>}
      {accessDenied && (
        <p className="mt-3 text-xs text-gray-500">
          Reviewer access is not enabled for this account.
        </p>
      )}

      {expanded && (
        <div className="mt-5 space-y-4">
          {applications.length === 0 && !loading && (
            <p className="rounded-xl bg-gray-50 p-4 text-sm text-gray-500">
              There are no pending seller applications.
            </p>
          )}
          {applications.map((application) => (
            <article key={application.user_id} className="rounded-2xl border border-gray-200 bg-white p-5">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h4 className="font-bold text-gray-900">{application.shop_name}</h4>
                <StatusPill status={application.status} />
              </div>
              <ApplicationDetails application={application} />

              <label className="mt-5 block">
                <span className="text-xs font-semibold text-gray-600">Internal reviewer notes (private)</span>
                <textarea
                  rows={2}
                  maxLength={2000}
                  value={notes[application.user_id] ?? ''}
                  onChange={(event) => setNotes((current) => ({
                    ...current,
                    [application.user_id]: event.target.value,
                  }))}
                  className="mt-2 w-full rounded-xl border border-gray-200 p-3 text-sm outline-none focus:border-[#075E46]"
                />
              </label>

              <label className="mt-3 block">
                <span className="text-xs font-semibold text-gray-600">Rejection reason (shown to applicant if rejected)</span>
                <textarea
                  rows={2}
                  maxLength={2000}
                  value={reasons[application.user_id] ?? ''}
                  onChange={(event) => setReasons((current) => ({
                    ...current,
                    [application.user_id]: event.target.value,
                  }))}
                  className="mt-2 w-full rounded-xl border border-gray-200 p-3 text-sm outline-none focus:border-[#075E46]"
                />
              </label>

              <div className="mt-4 flex flex-wrap gap-2">
                <button
                  type="button"
                  disabled={Boolean(actionId)}
                  onClick={() => void review(application, 'approve')}
                  className="rounded-xl bg-[#075E46] px-4 py-2.5 text-xs font-semibold text-white hover:bg-[#064E3B] disabled:opacity-50"
                >
                  {actionId === `${application.user_id}:approve` ? 'Approving...' : 'Approve seller'}
                </button>
                <button
                  type="button"
                  disabled={Boolean(actionId)}
                  onClick={() => void review(application, 'reject')}
                  className="rounded-xl border border-red-200 px-4 py-2.5 text-xs font-semibold text-red-700 hover:bg-red-50 disabled:opacity-50"
                >
                  {actionId === `${application.user_id}:reject` ? 'Rejecting...' : 'Reject application'}
                </button>
              </div>
            </article>
          ))}
        </div>
      )}
    </section>
  )
}

export default function SellerVerification() {
  const [application, setApplication] = useState<SellerApplication | null>(null)
  const [form, setForm] = useState<ApplicationForm>(emptyForm)
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')

  useEffect(() => {
    let active = true

    marketplaceRequest<{ application: SellerApplication | null }>(
      '/api/v1/marketplace/seller-application',
    )
      .then((data) => {
        if (!active) return
        setApplication(data.application)
        if (data.application) {
          setForm({
            seller_type: data.application.seller_type,
            shop_name: data.application.shop_name ?? '',
            shop_description: data.application.shop_description ?? '',
            legal_name: data.application.legal_name ?? '',
            company_registration_number: data.application.company_registration_number ?? '',
            country: data.application.country ?? '',
            city: data.application.city ?? '',
            business_address: data.application.business_address ?? '',
            contact_email: data.application.contact_email ?? '',
            contact_phone: data.application.contact_phone ?? '',
            website_url: data.application.website_url ?? '',
          })
        }
      })
      .catch((err: unknown) => {
        if (active) {
          setError(err instanceof Error ? err.message : 'Unable to load your seller application.')
        }
      })
      .finally(() => {
        if (active) setLoading(false)
      })

    return () => {
      active = false
    }
  }, [])

  function update<K extends keyof ApplicationForm>(key: K, value: ApplicationForm[K]) {
    setForm((current) => ({ ...current, [key]: value }))
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setSaving(true)
    setError('')
    setMessage('')

    try {
      const data = await marketplaceRequest<{ application: SellerApplication }>(
        '/api/v1/marketplace/seller-application',
        {
          method: 'POST',
          body: JSON.stringify({
            ...form,
            shop_description: form.shop_description.trim() || null,
            company_registration_number: form.company_registration_number.trim() || null,
            city: form.city.trim() || null,
            business_address: form.business_address.trim() || null,
            contact_email: form.contact_email.trim() || null,
            contact_phone: form.contact_phone.trim() || null,
            website_url: form.website_url.trim() || null,
          }),
        },
      )
      setApplication(data.application)
      setMessage('Your seller application has been submitted successfully.')
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to submit your application.')
    } finally {
      setSaving(false)
    }
  }

  if (loading) {
    return <div className="flex flex-1 items-center justify-center p-8 text-sm text-gray-500">Loading your shop...</div>
  }

  return (
    <div className="min-h-0 flex-1 overflow-y-auto bg-[#f7f7f5] p-3 sm:p-6 lg:p-8">
      <div className="mx-auto w-full min-w-0 max-w-3xl">
        <div className="rounded-2xl border border-gray-200 bg-white p-4 sm:p-6 lg:p-8">
          <p className="text-xs font-bold uppercase tracking-[0.16em] text-[#075E46]">NowV Marketplace</p>
          <h2 className="mt-2 text-2xl font-bold tracking-tight text-gray-900">My Shop</h2>
          <p className="mt-2 max-w-2xl text-sm leading-6 text-gray-500">
            Apply to become a verified seller on NowV. Once approved, you will be able to publish products and connect with buyers.
          </p>

          {error && <p role="alert" className="mt-5 rounded-xl bg-red-50 p-3 text-sm text-red-700">{error}</p>}
          {message && <p role="status" className="mt-5 rounded-xl bg-green-50 p-3 text-sm text-green-800">{message}</p>}

          {application?.status === 'approved' ? (
            <div className="mt-7 rounded-2xl border border-green-200 bg-green-50 p-5">
              <StatusPill status="approved" />
              <h3 className="mt-3 text-lg font-bold text-gray-900">Your seller account is verified</h3>
              <p className="mt-1 text-sm text-gray-600">
                Your shop is approved. You can now manage your product listings.
              </p>
              <ApplicationDetails application={application} />
              <SellerProductDashboard />
            </div>
          ) : application?.status === 'pending' ? (
            <div className="mt-7 rounded-2xl border border-amber-200 bg-amber-50 p-5">
              <StatusPill status="pending" />
              <h3 className="mt-3 text-lg font-bold text-gray-900">Your application is being reviewed</h3>
              <p className="mt-1 text-sm leading-6 text-gray-600">
                You can continue using NowV while our team reviews your seller information. We will update this page when a decision is made.
              </p>
              <ApplicationDetails application={application} />
            </div>
          ) : (
            <>
              {application?.status === 'rejected' && (
                <div className="mt-6 rounded-2xl border border-red-200 bg-red-50 p-5">
                  <StatusPill status="rejected" />
                  <h3 className="mt-3 font-bold text-gray-900">Your application needs changes</h3>
                  <p className="mt-2 text-sm leading-6 text-red-800">
                    {application.rejection_reason || 'Please review and correct your application before resubmitting.'}
                  </p>
                  <p className="mt-2 text-xs text-gray-500">Update the information below and submit again.</p>
                </div>
              )}

              <form onSubmit={submit} className="mt-7 space-y-5">
                <div>
                  <label className="block text-xs font-semibold text-gray-600">Seller account type *</label>
                  <div className="mt-2 grid grid-cols-2 gap-3">
                    {(['individual', 'company'] as const).map((type) => (
                      <button
                        key={type}
                        type="button"
                        onClick={() => update('seller_type', type)}
                        className={`rounded-xl border px-4 py-3 text-sm font-semibold capitalize transition ${
                          form.seller_type === type
                            ? 'border-[#075E46] bg-green-50 text-[#075E46]'
                            : 'border-gray-200 text-gray-600 hover:bg-gray-50'
                        }`}
                      >
                        {type}
                      </button>
                    ))}
                  </div>
                </div>

                <div className="grid gap-4 md:grid-cols-2">
                  <Field label="Shop name" value={form.shop_name} onChange={(v) => update('shop_name', v)} required maxLength={120} />
                  <Field label="Legal name" value={form.legal_name} onChange={(v) => update('legal_name', v)} required maxLength={200} />
                  {form.seller_type === 'company' && (
                    <Field label="Company registration number" value={form.company_registration_number} onChange={(v) => update('company_registration_number', v)} required maxLength={120} />
                  )}
                  <Field label="Country" value={form.country} onChange={(v) => update('country', v)} required maxLength={100} />
                  <Field label="City" value={form.city} onChange={(v) => update('city', v)} maxLength={120} />
                  <Field label="Contact email" value={form.contact_email} onChange={(v) => update('contact_email', v)} type="email" />
                  <Field label="Contact phone" value={form.contact_phone} onChange={(v) => update('contact_phone', v)} maxLength={40} />
                  <Field label="Website" value={form.website_url} onChange={(v) => update('website_url', v)} type="url" maxLength={500} placeholder="https://" />
                </div>

                <label className="block">
                  <span className="text-xs font-semibold text-gray-600">Business address</span>
                  <textarea
                    rows={2}
                    maxLength={500}
                    value={form.business_address}
                    onChange={(event) => update('business_address', event.target.value)}
                    className="mt-2 w-full rounded-xl border border-gray-200 p-3 text-sm outline-none focus:border-[#075E46]"
                  />
                </label>

                <label className="block">
                  <span className="text-xs font-semibold text-gray-600">Shop description</span>
                  <textarea
                    rows={4}
                    maxLength={2000}
                    value={form.shop_description}
                    onChange={(event) => update('shop_description', event.target.value)}
                    placeholder="Tell buyers about your business and the products you supply."
                    className="mt-2 w-full rounded-xl border border-gray-200 p-3 text-sm outline-none focus:border-[#075E46]"
                  />
                </label>

                <button
                  type="submit"
                  disabled={saving}
                  className="w-full rounded-xl bg-[#075E46] px-5 py-3.5 text-sm font-semibold text-white transition hover:bg-[#064E3B] disabled:cursor-not-allowed disabled:opacity-50 sm:w-auto"
                >
                  {saving ? 'Submitting...' : application ? 'Resubmit application' : 'Submit seller application'}
                </button>
              </form>
            </>
          )}
        </div>

        <ReviewerQueue />
      </div>
    </div>
  )
}
