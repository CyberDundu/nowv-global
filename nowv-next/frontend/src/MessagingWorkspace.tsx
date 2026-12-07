import { lazy, Suspense, useCallback, useEffect, useRef, useState, type ChangeEvent, type FormEvent } from 'react'
import type { MarketplaceSeller } from './Marketplace'
import type { LiveKitAccessResponse } from './LiveCallRoom'
const SellerVerification = lazy(() => import('./SellerVerification'))
const Marketplace = lazy(() => import('./Marketplace'))
const LiveCallRoom = lazy(() => import('./LiveCallRoom'))

type CurrentUser = {
  username: string | null
  display_name: string
  preferred_lang: string
}

type UserProfile = {
  is_online?: boolean
  nowv_id: string
  username: string | null
  display_name: string
  preferred_lang: string
}

type Conversation = {
  unread_count?: number
  conversation_id: string
  created_at: string
  updated_at: string
  other_user: UserProfile
}

type CallRecord = {
  call_id: string
  conversation_id: string
  caller_id: string
  recipient_id?: string
  caller_username?: string | null
  caller_display_name?: string | null
  call_type: 'voice' | 'video'
  status: 'ringing' | 'accepted' | 'rejected' | 'cancelled' | 'missed' | 'ended'
  created_at?: string
  expires_at?: string
}

type ProductShareSnapshot = {
  product_id: string
  name: string
  description: string | null
  price: string | number
  currency: string
  available_quantity: number
  availability_status: string
  images: {
    image_id: string
    url: string
    alt_text: string | null
    display_order: number
  }[]
  seller: {
    user_id: string
    username: string | null
    display_name: string
    shop_name: string
    shop_description: string | null
    country: string
    city: string | null
  }
}

type ChatMessage = {
  message_id: string
  conversation_id: string
  sender_id: string
  body: string
  created_at: string
  updated_at?: string
  edited_at?: string | null
  deleted_at?: string | null
  message_type?: 'text' | 'voice' | 'attachment' | 'product' | 'marketplace_offer'
  marketplace_offer_id?: string | null
  shared_product_snapshot?: ProductShareSnapshot | null
  attachment_mime_type?: string | null
  attachment_filename?: string | null
  attachment_size_bytes?: number | null
  attachment_kind?: 'photo' | 'video' | 'document' | null
  attachment_caption?: string | null
  audio_duration_ms?: number | null
  transcription?: string | null
  transcription_language?: string | null
  translated_text?: string | null
  source_language?: string | null
  target_language?: string | null
  translated_audio_available?: boolean
  upload_status?: 'uploading' | 'failed' | 'cancelled'
  send_status?: 'sending' | 'failed'
  local_audio_url?: string
  reply_preview?: {
    available: boolean
    message_id?: string
    sender_id?: string
    body?: string | null
    message_type?: string
  }
}

type MarketplaceOfferProduct = {
  product_id: string
  seller_id: string
  name: string
  description: string | null
  price: string | number
  currency: string
  available_quantity: number
  availability_status: string
  status?: string
  offer_owner_label?: 'Your product' | 'Their product'
  images: {
    image_id: string
    url: string
    alt_text: string | null
    display_order: number
  }[]
}

type MarketplaceOfferRecord = {
  offer_id: string
  negotiation_id: string
  parent_offer_id: string | null
  offer_number: number
  sender_id: string
  recipient_id: string
  quantity: number
  unit_price: string | number
  currency: string
  note: string | null
  status: 'pending' | 'accepted' | 'rejected' | 'countered' | 'expired'
  expires_at: string
  responded_at: string | null
  created_at: string
}

type MarketplaceNegotiationRecord = {
  negotiation_id: string
  conversation_id: string
  product_id: string
  buyer_id: string
  seller_id: string
  status: 'open' | 'agreed' | 'closed'
  created_at: string
  updated_at: string
}

type MarketplaceNegotiationResponse = {
  negotiation: MarketplaceNegotiationRecord
  offers: MarketplaceOfferRecord[]
}

type MarketplaceOfferCreateResponse = {
  result: 'created'
  negotiation: MarketplaceNegotiationRecord
  offer: MarketplaceOfferRecord
  message_id: string
}

type MarketplaceOfferActionResponse = {
  result: 'accepted' | 'rejected' | 'countered' | 'expired'
  negotiation?: MarketplaceNegotiationRecord
  negotiation_id?: string
  previous_offer?: MarketplaceOfferRecord
  offer?: MarketplaceOfferRecord
  message_id?: string
}

type PendingVoiceUpload = {
  blob: Blob
  durationMs: number
  mimeType: string
  conversationId: string
  sourceLanguage: string
  localAudioUrl: string
  message: ChatMessage
}

type PendingTextMessage = {
  body: string
  conversationId: string
  sourceLanguage: string
  replyToMessageId: string | null
  message: ChatMessage
  inFlight: boolean
}

const SUPPORTED_LANGUAGES = [
  'Hausa',
  'English',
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
] as const

type IncomingMessage = ChatMessage & {
  sender_display_name: string
}

type View = 'chats' | 'people' | 'profile' | 'shop' | 'marketplace'

type PersistedWorkspaceState = {
  view: View
  conversationId: string | null
  marketplaceProductId: string | null
}

const WORKSPACE_STATE_KEY = 'nowv:workspace:v1'

function readPersistedWorkspaceState(): PersistedWorkspaceState | null {
  try {
    const raw = window.sessionStorage.getItem(WORKSPACE_STATE_KEY)
    if (!raw) return null

    const parsed: unknown = JSON.parse(raw)
    if (!parsed || typeof parsed !== 'object') return null

    const value = parsed as Record<string, unknown>
    const validViews: View[] = [
      'chats',
      'people',
      'profile',
      'shop',
      'marketplace',
    ]

    if (
      typeof value.view !== 'string' ||
      !validViews.includes(value.view as View)
    ) {
      return null
    }

    return {
      view: value.view as View,
      conversationId:
        typeof value.conversationId === 'string'
          ? value.conversationId
          : null,
      marketplaceProductId:
        typeof value.marketplaceProductId === 'string'
          ? value.marketplaceProductId
          : null,
    }
  } catch {
    return null
  }
}

type TimelineItem =
  | { kind: 'message'; timestamp: number; message: ChatMessage }
  | { kind: 'call'; timestamp: number; call: CallRecord }

function buildTimelineItems(
  messages: ChatMessage[],
  calls: CallRecord[],
  conversationId: string,
): TimelineItem[] {
  const items: TimelineItem[] = [
    ...messages.map((message): TimelineItem => {
      const parsed = Date.parse(message.created_at)
      return {
        kind: 'message',
        timestamp: Number.isFinite(parsed) ? parsed : 0,
        message,
      }
    }),
    ...calls
      .filter((call) => call.conversation_id === conversationId)
      .map((call): TimelineItem => {
        const parsed = Date.parse(call.created_at ?? '')
        return {
          kind: 'call',
          timestamp: Number.isFinite(parsed) ? parsed : 0,
          call,
        }
      }),
  ]

  return items.sort((a, b) => a.timestamp - b.timestamp)
}

function formatDuration(milliseconds?: number | null): string {
  const seconds = Math.floor(Math.max(0, milliseconds ?? 0) / 1000)
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`
}

function formatFileSize(bytes?: number | null): string {
  if (typeof bytes !== 'number' || !Number.isFinite(bytes) || bytes < 0) return ''
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
}

function apiError(data: unknown, fallback: string): string {
  if (data && typeof data === 'object' && 'detail' in data) {
    const detail = (data as { detail: unknown }).detail
    if (typeof detail === 'string') return detail
    if (Array.isArray(detail)) {
      return detail
        .map((item) =>
          item && typeof item === 'object' && 'msg' in item
            ? String(item.msg)
            : 'Please check your information.'
        )
        .join(' ')
    }
  }
  return fallback
}

async function apiRequest<T>(
  path: string,
  init: RequestInit = {}
): Promise<T> {
  const headers = new Headers(init.headers)

  if (
    init.body &&
    !headers.has('Content-Type') &&
    !(init.body instanceof FormData)
  ) {
    headers.set('Content-Type', 'application/json')
  }

  const response = await fetch(path, {
    ...init,
    headers,
    credentials: 'include',
  })

  if (response.status === 204) return undefined as T
  const data: unknown = await response.json().catch(() => null)

  if (!response.ok) {
    throw new Error(apiError(data, 'Something went wrong. Please try again.'))
  }

  return data as T
}

function initials(name: string): string {
  return name
    .trim()
    .split(/\s+/)
    .slice(0, 2)
    .map((part) => part.charAt(0).toUpperCase())
    .join('')
}

function formatTime(value: string): string {
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return ''

  return new Intl.DateTimeFormat(undefined, {
    hour: '2-digit',
    minute: '2-digit',
  }).format(date)
}

function NowVSymbol({ small = false }: { small?: boolean }) {
  return (
    <img
      src="/nowv-symbol.jpeg"
      alt="NowV"
      className={small ? 'h-9 w-9 object-contain' : 'h-11 w-11 object-contain'}
    />
  )
}

function formatMarketplaceOfferPrice(
  value: string | number,
  currency: string,
): string {
  const amount = Number(value)
  if (!Number.isFinite(amount)) return `${value} ${currency}`

  try {
    return new Intl.NumberFormat(undefined, {
      style: 'currency',
      currency,
      maximumFractionDigits: 6,
    }).format(amount)
  } catch {
    return `${value} ${currency}`
  }
}

function MarketplaceOfferCard({
  offerId,
  peerUserId,
  onNewOfferMessage,
}: {
  offerId: string
  peerUserId: string
  onNewOfferMessage: (message: ChatMessage) => void
}) {
  const [negotiationData, setNegotiationData] =
    useState<MarketplaceNegotiationResponse | null>(null)
  const [product, setProduct] = useState<MarketplaceOfferProduct | null>(null)
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState('')
  const [actionError, setActionError] = useState('')
  const [notice, setNotice] = useState('')
  const [busy, setBusy] = useState('')
  const [counterOpen, setCounterOpen] = useState(false)
  const [counterQuantity, setCounterQuantity] = useState('1')
  const [counterPrice, setCounterPrice] = useState('')
  const [counterCurrency, setCounterCurrency] = useState('CNY')
  const [counterNote, setCounterNote] = useState('')

  const loadNegotiation = useCallback(
    async (showLoading: boolean) => {
      if (!offerId) return

      if (showLoading) setLoading(true)

      try {
        const result = await apiRequest<MarketplaceNegotiationResponse>(
          `/api/v1/marketplace/offers/${offerId}/negotiation`,
        )
        setNegotiationData(result)
        setLoadError('')
      } catch (err) {
        if (showLoading) {
          setLoadError(
            err instanceof Error
              ? err.message
              : 'Unable to load this offer.',
          )
        }
      } finally {
        if (showLoading) setLoading(false)
      }
    },
    [offerId],
  )

  useEffect(() => {
    const timer = window.setTimeout(() => {
      void loadNegotiation(true)
    }, 0)

    return () => window.clearTimeout(timer)
  }, [loadNegotiation])

  const negotiation = negotiationData?.negotiation ?? null
  const offer =
    negotiationData?.offers.find((item) => item.offer_id === offerId) ?? null

  useEffect(() => {
    const productId = negotiation?.product_id
    if (!productId) return

    let active = true

    void apiRequest<{ product: MarketplaceOfferProduct }>(
      `/api/v1/marketplace/products/${productId}`,
    )
      .then((result) => {
        if (active) setProduct(result.product)
      })
      .catch(() => {
        if (active) setProduct(null)
      })

    return () => {
      active = false
    }
  }, [negotiation?.product_id])

  // Keep pending offers current while the conversation is open.
  useEffect(() => {
    if (offer?.status !== 'pending') return

    const timer = window.setInterval(() => {
      void loadNegotiation(false)
    }, 10000)

    return () => window.clearInterval(timer)
  }, [offer?.status, loadNegotiation])

  async function respondToOffer(
    action: 'accept' | 'reject' | 'counter',
    terms?: {
      quantity: number
      unit_price: string
      currency: string
      note: string | null
    },
  ) {
    if (!offer) return

    setBusy(action)
    setActionError('')
    setNotice('')

    try {
      const result = await apiRequest<MarketplaceOfferActionResponse>(
        `/api/v1/marketplace/offers/${offer.offer_id}/respond`,
        {
          method: 'POST',
          body: JSON.stringify({
            action,
            ...(terms ?? {}),
          }),
        },
      )

      if (
        result.result === 'countered' &&
        result.offer &&
        result.message_id &&
        result.negotiation
      ) {
        onNewOfferMessage({
          message_id: result.message_id,
          conversation_id: result.negotiation.conversation_id,
          sender_id: result.offer.sender_id,
          body: 'Structured offer',
          created_at: result.offer.created_at,
          message_type: 'marketplace_offer',
          marketplace_offer_id: result.offer.offer_id,
        })
        setNotice('Counteroffer sent.')
        setCounterOpen(false)
      } else if (result.result === 'accepted') {
        setNotice('Offer accepted.')
      } else if (result.result === 'rejected') {
        setNotice('Offer rejected.')
      } else if (result.result === 'expired') {
        setNotice('This offer expired before your response was recorded.')
      }

      await loadNegotiation(false)
    } catch (err) {
      setActionError(
        err instanceof Error ? err.message : 'Unable to respond to this offer.',
      )
    } finally {
      setBusy('')
    }
  }

  async function addAcceptedOfferToCart() {
    if (!offer) return

    setBusy('cart')
    setActionError('')
    setNotice('')

    try {
      await apiRequest<{ cart_item_id: string; cart: unknown }>(
        `/api/v1/marketplace/offers/${offer.offer_id}/add-to-cart`,
        { method: 'POST' },
      )
      setNotice('Accepted offer added to My Cart.')
    } catch (err) {
      setActionError(
        err instanceof Error ? err.message : 'Unable to add this offer to cart.',
      )
    } finally {
      setBusy('')
    }
  }

  if (!offerId) {
    return (
      <div className="min-w-[220px] rounded-xl border border-amber-200 bg-amber-50 p-3 text-xs text-amber-800">
        This offer card is missing its offer reference.
      </div>
    )
  }

  if (loading) {
    return (
      <div className="min-w-[240px] rounded-xl border border-gray-200 bg-white p-4 text-xs text-gray-500">
        Loading structured offer…
      </div>
    )
  }

  if (loadError || !negotiation || !offer) {
    return (
      <div className="min-w-[240px] rounded-xl border border-red-200 bg-white p-3 text-xs text-red-700">
        {loadError || 'Offer details are unavailable.'}
        <button
          type="button"
          onClick={() => void loadNegotiation(true)}
          className="ml-2 font-semibold underline"
        >
          Retry
        </button>
      </div>
    )
  }

  // This is a direct two-person conversation. The peer's ID lets us
  // determine which side of the negotiation belongs to the current user.
  const currentUserIsRecipient = offer.recipient_id !== peerUserId
  const currentUserIsBuyer = negotiation.buyer_id !== peerUserId

  const statusLabels: Record<MarketplaceOfferRecord['status'], string> = {
    pending: 'Awaiting response',
    accepted: 'Accepted',
    rejected: 'Rejected',
    countered: 'Countered',
    expired: 'Expired',
  }

  return (
    <div className="w-[min(360px,72vw)] min-w-[240px] overflow-hidden rounded-xl border border-gray-200 bg-white text-gray-800 shadow-sm">
      <div className="flex items-start justify-between gap-3 border-b border-gray-100 bg-[#FAFAF8] px-3 py-3">
        <div className="min-w-0">
          <p className="text-[10px] font-bold uppercase tracking-wider text-[#D85F12]">
            Structured offer
          </p>
          <p className="mt-1 break-words text-sm font-semibold text-gray-900">
            {product?.name || 'Marketplace product'}
          </p>
          <p className="mt-1 text-[11px] text-gray-500">
            Offer #{offer.offer_number}
          </p>
        </div>
        <span
          className={`shrink-0 rounded-full px-2 py-1 text-[10px] font-semibold ${
            offer.status === 'accepted'
              ? 'bg-green-100 text-green-800'
              : offer.status === 'pending'
                ? 'bg-amber-100 text-amber-800'
                : offer.status === 'rejected' || offer.status === 'expired'
                  ? 'bg-gray-100 text-gray-600'
                  : 'bg-blue-100 text-blue-800'
          }`}
        >
          {statusLabels[offer.status]}
        </span>
      </div>

      {product?.images?.[0]?.url && (
        <img
          src={product.images[0].url}
          alt={product.images[0].alt_text || product.name}
          loading="lazy"
          className="h-32 w-full bg-gray-50 object-cover"
        />
      )}

      <div className="space-y-3 p-3">
        <div className="grid grid-cols-2 gap-3">
          <div>
            <p className="text-[10px] font-medium uppercase tracking-wide text-gray-400">
              Quantity
            </p>
            <p className="mt-1 text-sm font-semibold">{offer.quantity}</p>
          </div>
          <div>
            <p className="text-[10px] font-medium uppercase tracking-wide text-gray-400">
              Unit price
            </p>
            <p className="mt-1 break-words text-sm font-semibold">
              {formatMarketplaceOfferPrice(offer.unit_price, offer.currency)}
            </p>
          </div>
        </div>

        <div className="rounded-lg bg-gray-50 px-3 py-2">
          <p className="text-[10px] font-medium uppercase tracking-wide text-gray-400">
            Offer subtotal
          </p>
          <p className="mt-1 text-base font-bold text-gray-900">
            {formatMarketplaceOfferPrice(
              Number(offer.unit_price) * offer.quantity,
              offer.currency,
            )}
          </p>
          <p className="mt-1 text-[10px] text-gray-500">
            Shipping and payment are not included.
          </p>
        </div>

        {offer.note && (
          <div>
            <p className="text-[10px] font-semibold uppercase tracking-wide text-gray-400">
              Note
            </p>
            <p className="mt-1 whitespace-pre-wrap break-words text-xs leading-5 text-gray-700">
              {offer.note}
            </p>
          </div>
        )}

        {offer.status === 'pending' && (
          <p className="text-[10px] text-gray-500">
            Expires {new Date(offer.expires_at).toLocaleString()}
          </p>
        )}

        {offer.status === 'pending' && currentUserIsRecipient && (
          <div className="space-y-2 border-t border-gray-100 pt-3">
            <div className="grid grid-cols-2 gap-2">
              <button
                type="button"
                onClick={() => void respondToOffer('accept')}
                disabled={Boolean(busy)}
                className="rounded-lg bg-[#075E46] px-3 py-2 text-xs font-semibold text-white hover:bg-[#064E3B] disabled:opacity-40"
              >
                {busy === 'accept' ? 'Accepting…' : 'Accept'}
              </button>
              <button
                type="button"
                onClick={() => void respondToOffer('reject')}
                disabled={Boolean(busy)}
                className="rounded-lg border border-gray-200 px-3 py-2 text-xs font-semibold text-gray-700 hover:bg-gray-50 disabled:opacity-40"
              >
                {busy === 'reject' ? 'Rejecting…' : 'Reject'}
              </button>
            </div>

            {!counterOpen ? (
              <button
                type="button"
                onClick={() => {
                  setCounterQuantity(String(offer.quantity))
                  setCounterPrice(String(offer.unit_price))
                  setCounterCurrency(offer.currency)
                  setCounterNote('')
                  setCounterOpen(true)
                  setActionError('')
                }}
                disabled={Boolean(busy)}
                className="w-full rounded-lg border border-[#075E46] px-3 py-2 text-xs font-semibold text-[#075E46] hover:bg-green-50 disabled:opacity-40"
              >
                Make a counteroffer
              </button>
            ) : (
              <form
                onSubmit={(event) => {
                  event.preventDefault()
                  void respondToOffer('counter', {
                    quantity: Number(counterQuantity),
                    unit_price: counterPrice,
                    currency: counterCurrency.trim().toUpperCase(),
                    note: counterNote.trim() || null,
                  })
                }}
                className="space-y-2 rounded-lg border border-gray-200 p-3"
              >
                <p className="text-xs font-semibold text-gray-800">
                  Your counteroffer
                </p>
                <div className="grid grid-cols-2 gap-2">
                  <label className="text-[10px] font-medium text-gray-500">
                    Quantity
                    <input
                      type="number"
                      min="1"
                      max="10000"
                      step="1"
                      required
                      value={counterQuantity}
                      onChange={(event) => setCounterQuantity(event.target.value)}
                      className="mt-1 w-full rounded-lg border border-gray-200 px-2 py-2 text-xs text-gray-900"
                    />
                  </label>
                  <label className="text-[10px] font-medium text-gray-500">
                    Unit price
                    <input
                      type="number"
                      min="0.000001"
                      step="0.000001"
                      required
                      value={counterPrice}
                      onChange={(event) => setCounterPrice(event.target.value)}
                      className="mt-1 w-full rounded-lg border border-gray-200 px-2 py-2 text-xs text-gray-900"
                    />
                  </label>
                </div>
                <label className="block text-[10px] font-medium text-gray-500">
                  Currency
                  <input
                    type="text"
                    required
                    minLength={3}
                    maxLength={3}
                    pattern="[A-Z]{3}"
                    value={counterCurrency}
                    onChange={(event) =>
                      setCounterCurrency(event.target.value.toUpperCase())
                    }
                    className="mt-1 w-full rounded-lg border border-gray-200 px-2 py-2 text-xs uppercase text-gray-900"
                  />
                </label>
                <label className="block text-[10px] font-medium text-gray-500">
                  Note (optional)
                  <textarea
                    rows={2}
                    maxLength={500}
                    value={counterNote}
                    onChange={(event) => setCounterNote(event.target.value)}
                    className="mt-1 w-full resize-y rounded-lg border border-gray-200 px-2 py-2 text-xs text-gray-900"
                  />
                </label>
                <div className="flex gap-2">
                  <button
                    type="submit"
                    disabled={Boolean(busy)}
                    className="flex-1 rounded-lg bg-[#075E46] px-3 py-2 text-xs font-semibold text-white disabled:opacity-40"
                  >
                    {busy === 'counter' ? 'Sending…' : 'Send counteroffer'}
                  </button>
                  <button
                    type="button"
                    onClick={() => setCounterOpen(false)}
                    disabled={Boolean(busy)}
                    className="rounded-lg border border-gray-200 px-3 py-2 text-xs text-gray-600"
                  >
                    Cancel
                  </button>
                </div>
              </form>
            )}
          </div>
        )}

        {offer.status === 'accepted' && currentUserIsBuyer && (
          <button
            type="button"
            onClick={() => void addAcceptedOfferToCart()}
            disabled={Boolean(busy)}
            className="w-full rounded-lg bg-[#075E46] px-3 py-2 text-xs font-semibold text-white hover:bg-[#064E3B] disabled:opacity-40"
          >
            {busy === 'cart' ? 'Adding to cart…' : 'Add accepted offer to My Cart'}
          </button>
        )}

        {offer.status === 'accepted' && !currentUserIsBuyer && (
          <p className="text-xs font-medium text-green-700">
            The buyer can add this accepted offer to their cart.
          </p>
        )}

        <details className="border-t border-gray-100 pt-2">
          <summary className="cursor-pointer text-[11px] font-semibold text-gray-600">
            Negotiation history ({negotiationData?.offers.length ?? 0})
          </summary>
          <div className="mt-2 space-y-2">
            {negotiationData?.offers.map((historyOffer) => (
              <div
                key={historyOffer.offer_id}
                className={`rounded-lg border p-2 ${
                  historyOffer.offer_id === offer.offer_id
                    ? 'border-[#075E46]/40 bg-green-50/50'
                    : 'border-gray-100 bg-gray-50'
                }`}
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="text-[10px] font-semibold text-gray-700">
                    Offer #{historyOffer.offer_number}
                  </span>
                  <span className="text-[10px] text-gray-500">
                    {statusLabels[historyOffer.status]}
                  </span>
                </div>
                <p className="mt-1 text-xs font-medium text-gray-800">
                  {historyOffer.quantity} ×{' '}
                  {formatMarketplaceOfferPrice(
                    historyOffer.unit_price,
                    historyOffer.currency,
                  )}
                </p>
                {historyOffer.note && (
                  <p className="mt-1 whitespace-pre-wrap break-words text-[10px] text-gray-500">
                    {historyOffer.note}
                  </p>
                )}
              </div>
            ))}
          </div>
        </details>

        {notice && (
          <p role="status" className="text-xs font-medium text-green-700">
            {notice}
          </p>
        )}
        {actionError && (
          <p role="alert" className="text-xs text-red-600">
            {actionError}
          </p>
        )}
      </div>
    </div>
  )
}

function MessagingWorkspace({
  currentUser,
  onLogout,
  isSubmitting,
  workspaceMessage,
  onUpdateCurrentUser,
}: {
  currentUser: CurrentUser
  onLogout: () => void
  isSubmitting: boolean
  workspaceMessage: string
  onUpdateCurrentUser: (user: CurrentUser) => void
}) {
  const [restoredWorkspaceState] = useState<PersistedWorkspaceState | null>(
    () => readPersistedWorkspaceState(),
  )
  const [view, setView] = useState<View>(
    restoredWorkspaceState?.view ?? 'chats',
  )
  const [marketplaceProductId, setMarketplaceProductId] = useState<string | null>(
    restoredWorkspaceState?.marketplaceProductId ?? null,
  )
  const [workspaceStateReady, setWorkspaceStateReady] = useState(false)
  const restoredConversationIdRef = useRef(
    restoredWorkspaceState?.conversationId ?? null,
  )
  const [conversations, setConversations] = useState<Conversation[]>([])
  const [selectedConversation, setSelectedConversation] =
    useState<Conversation | null>(null)
  const [incomingCalls, setIncomingCalls] = useState<CallRecord[]>([])
  const [conversationCalls, setConversationCalls] = useState<CallRecord[]>([])
  const [peerTyping, setPeerTyping] = useState<{
    conversationId: string
    isTyping: boolean
  } | null>(null)
  const [outgoingCall, setOutgoingCall] = useState<CallRecord | null>(null)
  const [activeCall, setActiveCall] = useState<CallRecord | null>(null)
  const [callActionBusy, setCallActionBusy] = useState(false)
  const [callNotice, setCallNotice] = useState('')
  const fetchLiveKitAccess = useCallback(
    (callId: string) =>
      apiRequest<LiveKitAccessResponse>(
        `/api/v1/calls/${callId}/token`,
        { method: 'POST' }
      ),
    []
  )
  const [messages, setMessages] = useState<ChatMessage[]>([])
  const [searchQuery, setSearchQuery] = useState('')
  const [searchResults, setSearchResults] = useState<UserProfile[]>([])
  const [searchLoading, setSearchLoading] = useState(false)
  const [conversationLoading, setConversationLoading] = useState(true)
  const [messagesLoading, setMessagesLoading] = useState(false)
  const [creatingConversation, setCreatingConversation] = useState(false)
  const [sending, setSending] = useState(false)
  const [isRecording, setIsRecording] = useState(false)
  const [voiceSending, setVoiceSending] = useState(false)
  const [attachmentSending, setAttachmentSending] = useState(false)
  const [attachmentUploadFailed, setAttachmentUploadFailed] = useState(false)
  const [selectedAttachment, setSelectedAttachment] = useState<File | null>(null)
  const [attachmentCaption, setAttachmentCaption] = useState('')
  const [attachmentPreviewUrls, setAttachmentPreviewUrls] = useState<Record<string, string>>({})
  const [draft, setDraft] = useState('')
  const [offerComposerOpen, setOfferComposerOpen] = useState(false)
  const [offerComposerConversationId, setOfferComposerConversationId] =
    useState<string | null>(null)
  const [offerProducts, setOfferProducts] = useState<MarketplaceOfferProduct[]>([])
  const [offerProductsLoading, setOfferProductsLoading] = useState(false)
  const [offerProductId, setOfferProductId] = useState('')
  const [offerQuantity, setOfferQuantity] = useState('1')
  const [offerUnitPrice, setOfferUnitPrice] = useState('')
  const [offerCurrency, setOfferCurrency] = useState('CNY')
  const [offerNote, setOfferNote] = useState('')
  const [offerSubmitting, setOfferSubmitting] = useState(false)
  const [offerComposerError, setOfferComposerError] = useState('')
  const [offerNotice, setOfferNotice] = useState('')
  const [contextMenuMessageId, setContextMenuMessageId] = useState<string | null>(null)
  const [replyingTo, setReplyingTo] = useState<ChatMessage | null>(null)
  const [forwardingMessage, setForwardingMessage] = useState<ChatMessage | null>(null)
  const [editingMessageId, setEditingMessageId] = useState<string | null>(null)
  const [error, setError] = useState('')
  const [forwardSuccess, setForwardSuccess] = useState('')
  const [profileDisplayName, setProfileDisplayName] = useState(currentUser.display_name)
  const [profilePreferredLang, setProfilePreferredLang] = useState(currentUser.preferred_lang)
  const [profileSaving, setProfileSaving] = useState(false)
  const [profileError, setProfileError] = useState('')
  const [profileMessage, setProfileMessage] = useState('')
  const [notificationsEnabled, setNotificationsEnabled] = useState(false)
  const [notificationPermission, setNotificationPermission] = useState<
    'default' | 'granted' | 'denied' | 'unsupported'
  >('default')
  const incomingCursorRef = useRef<{
    createdAt: string
    messageId: string
  } | null>(null)
  const pendingProductShareMessagesRef = useRef(
    new Map<string, ChatMessage>(),
  )
  const incomingWatcherInFlightRef = useRef(false)
  const lastReadMessageIdRef = useRef<string | null>(null)
  const [searchError, setSearchError] = useState('')
  const messagesContainerRef = useRef<HTMLDivElement>(null)
  const shouldAutoScrollRef = useRef(true)
  const mediaRecorderRef = useRef<MediaRecorder | null>(null)
  const audioChunksRef = useRef<Blob[]>([])
  const attachmentInputRef = useRef<HTMLInputElement>(null)
  const attachmentUploadControllerRef = useRef<AbortController | null>(null)
  const attachmentPreviewUrlsRef = useRef<Record<string, string>>({})
  const attachmentPreviewLoadingRef = useRef(new Set<string>())
  const voiceStreamRef = useRef<MediaStream | null>(null)
  const recordingStartedAtRef = useRef<number>(0)
  const recordingLimitRef = useRef<number | null>(null)
  const typingConversationRef = useRef<string | null>(null)
  const typingHeartbeatRef = useRef<number | null>(null)
  const typingIdleTimeoutRef = useRef<number | null>(null)
  const pendingVoiceUploadsRef = useRef(new Map<string, PendingVoiceUpload>())
  const pendingTextMessagesRef = useRef(new Map<string, PendingTextMessage>())
  const voiceUploadControllerRef = useRef<{
    messageId: string
    controller: AbortController
  } | null>(null)
  const translationAudioRef = useRef<{
    audio: HTMLAudioElement | null
    objectUrl: string | null
    controller: AbortController | null
  }>({ audio: null, objectUrl: null, controller: null })
  const messageLongPressTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)

  useEffect(() => {
    return () => {
      if (messageLongPressTimerRef.current !== null) {
        clearTimeout(messageLongPressTimerRef.current)
      }
    }
  }, [])

  const selectedConversationId =
    selectedConversation?.conversation_id ?? null

  useEffect(() => {
    if (!workspaceStateReady) return

    try {
      window.sessionStorage.setItem(
        WORKSPACE_STATE_KEY,
        JSON.stringify({
          view,
          conversationId: selectedConversation?.conversation_id ?? null,
          marketplaceProductId:
            view === 'marketplace' ? marketplaceProductId : null,
        } satisfies PersistedWorkspaceState),
      )
    } catch {
      // Workspace navigation remains usable if browser storage is unavailable.
    }
  }, [
    workspaceStateReady,
    view,
    selectedConversation?.conversation_id,
    marketplaceProductId,
  ])


  const selectedOfferProduct =
    offerProducts.find((product) => product.product_id === offerProductId) ?? null
  const offerComposerVisible =
    offerComposerOpen && offerComposerConversationId === selectedConversationId

  function appendMarketplaceOfferMessage(message: ChatMessage) {
    setMessages((current) => {
      if (current.some((item) => item.message_id === message.message_id)) {
        return current
      }

      return [...current, message].sort((a, b) => {
        const first = Date.parse(a.created_at)
        const second = Date.parse(b.created_at)
        return (Number.isFinite(first) ? first : 0) -
          (Number.isFinite(second) ? second : 0)
      })
    })
  }

  async function openOfferComposer() {
    if (!selectedConversation) return

    const conversationId = selectedConversation.conversation_id
    const peerUserId = selectedConversation.other_user.nowv_id

    setOfferComposerConversationId(conversationId)
    setOfferComposerOpen(true)
    setOfferComposerError('')
    setOfferNotice('')
    setOfferProductsLoading(true)

    try {
      const [myResult, peerResult] = await Promise.all([
        apiRequest<{ products: MarketplaceOfferProduct[] }>(
          '/api/v1/marketplace/my-products?limit=100&offset=0',
        ),
        apiRequest<{ products: MarketplaceOfferProduct[] }>(
          `/api/v1/marketplace/products?limit=100&offset=0&seller_id=${encodeURIComponent(peerUserId)}`,
        ),
      ])

      if (selectedConversationId !== conversationId) return

      const myActiveProducts = (myResult.products ?? [])
        .filter((product) => product.status === 'active')
        .map((product) => ({
          ...product,
          offer_owner_label: 'Your product' as const,
        }))

      const peerActiveProducts = (peerResult.products ?? [])
        .filter((product) => !product.status || product.status === 'active')
        .map((product) => ({
          ...product,
          offer_owner_label: 'Their product' as const,
        }))

      const availableProducts = Array.from(
        new Map(
          [...myActiveProducts, ...peerActiveProducts].map((product) => [
            product.product_id,
            product,
          ]),
        ).values(),
      )

      setOfferProducts(availableProducts)

      const firstProduct = availableProducts[0]
      if (firstProduct) {
        setOfferProductId(firstProduct.product_id)
        setOfferQuantity('1')
        setOfferUnitPrice(String(firstProduct.price))
        setOfferCurrency(firstProduct.currency.toUpperCase())
      } else {
        setOfferProductId('')
        setOfferUnitPrice('')
      }
    } catch (err) {
      setOfferComposerError(
        err instanceof Error
          ? err.message
          : 'Unable to load the other participant’s active products.',
      )
    } finally {
      setOfferProductsLoading(false)
    }
  }

  async function submitMarketplaceOffer(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()

    if (!selectedConversation || !selectedOfferProduct) return

    setOfferSubmitting(true)
    setOfferComposerError('')
    setOfferNotice('')

    try {
      const result = await apiRequest<MarketplaceOfferCreateResponse>(
        '/api/v1/marketplace/offers',
        {
          method: 'POST',
          body: JSON.stringify({
            conversation_id: selectedConversation.conversation_id,
            product_id: selectedOfferProduct.product_id,
            quantity: Number(offerQuantity),
            unit_price: offerUnitPrice,
            currency: offerCurrency.trim().toUpperCase(),
            note: offerNote.trim() || null,
          }),
        },
      )

      appendMarketplaceOfferMessage({
        message_id: result.message_id,
        conversation_id: result.negotiation.conversation_id,
        sender_id: result.offer.sender_id,
        body: 'Structured offer',
        created_at: result.offer.created_at,
        message_type: 'marketplace_offer',
        marketplace_offer_id: result.offer.offer_id,
      })

      setOfferComposerOpen(false)
      setOfferNotice('Structured offer sent in this conversation.')
      setOfferNote('')
    } catch (err) {
      setOfferComposerError(
        err instanceof Error ? err.message : 'Unable to create this offer.',
      )
    } finally {
      setOfferSubmitting(false)
    }
  }


  // Clear the previous conversation's typing state when switching chats.
  useEffect(() => {
    return () => {
      const conversationId = typingConversationRef.current

      if (typingHeartbeatRef.current !== null) {
        window.clearInterval(typingHeartbeatRef.current)
        typingHeartbeatRef.current = null
      }
      if (typingIdleTimeoutRef.current !== null) {
        window.clearTimeout(typingIdleTimeoutRef.current)
        typingIdleTimeoutRef.current = null
      }

      typingConversationRef.current = null

      if (conversationId) {
        void apiRequest<void>(
          `/api/v1/messaging/conversations/${conversationId}/typing`,
          {
            method: 'POST',
            body: JSON.stringify({ is_typing: false }),
          },
        ).catch(() => undefined)
      }
    }
  }, [selectedConversationId])

  // Release microphone and attachment preview resources on unmount.
  useEffect(() => {
    const previewLoadingIds = attachmentPreviewLoadingRef.current
    const pendingVoiceUploads = pendingVoiceUploadsRef.current
    return () => {
      const attachmentController = attachmentUploadControllerRef.current
      attachmentUploadControllerRef.current = null
      attachmentController?.abort()
      if (recordingLimitRef.current !== null) {
        window.clearTimeout(recordingLimitRef.current)
      }
      const recorder = mediaRecorderRef.current
      if (recorder) {
        recorder.onstop = null
        recorder.onstart = null
        recorder.ondataavailable = null
        recorder.onerror = null
        if (recorder.state !== 'inactive') recorder.stop()
      }
      voiceStreamRef.current?.getTracks().forEach((track) => track.stop())
      Object.values(attachmentPreviewUrlsRef.current).forEach((url) => {
        URL.revokeObjectURL(url)
      })
      attachmentPreviewUrlsRef.current = {}
      previewLoadingIds.clear()
      pendingVoiceUploads.forEach((pending) => {
        URL.revokeObjectURL(pending.localAudioUrl)
      })
      pendingVoiceUploads.clear()

      voiceUploadControllerRef.current?.controller.abort()
      voiceUploadControllerRef.current = null
      const translationPlayback = translationAudioRef.current
      translationPlayback.controller?.abort()
      translationPlayback.audio?.pause()
      if (translationPlayback.objectUrl) {
        URL.revokeObjectURL(translationPlayback.objectUrl)
      }
      translationPlayback.audio = null
      translationPlayback.objectUrl = null
      translationPlayback.controller = null
    }
  }, [])

  // Refresh unread counts and peer presence while the inbox is open.
  useEffect(() => {
    let active = true

    async function refreshInboxStatus() {
      try {
        const data = await apiRequest<{ conversations: Conversation[] }>(
          '/api/v1/messaging/conversations'
        )
        if (!active) return
        setConversations(data.conversations)
        setSelectedConversation((current) => {
          if (!current) return current
          return (
            data.conversations.find(
              (item) => item.conversation_id === current.conversation_id
            ) ?? current
          )
        })
      } catch {
        // Keep the last successfully loaded inbox during temporary failures.
      }
    }

    const interval = window.setInterval(() => {
      void refreshInboxStatus()
    }, 5000)

    return () => {
      active = false
      window.clearInterval(interval)
    }
  }, [])

  // Record authenticated presence; the server determines the user and timestamp.
  useEffect(() => {
    async function heartbeat() {
      if (document.visibilityState !== 'visible') return
      try {
        await apiRequest<void>('/api/v1/messaging/presence', {
          method: 'POST',
        })
      } catch {
        // A missed heartbeat simply lets presence expire naturally.
      }
    }

    function onVisibilityChange() {
      if (document.visibilityState === 'visible') void heartbeat()
    }

    void heartbeat()
    const interval = window.setInterval(() => void heartbeat(), 30000)
    document.addEventListener('visibilitychange', onVisibilityChange)

    return () => {
      window.clearInterval(interval)
      document.removeEventListener('visibilitychange', onVisibilityChange)
    }
  }, [])

  async function refreshConversations() {
    const data = await apiRequest<{ conversations: Conversation[] }>(
      '/api/v1/messaging/conversations'
    )

    setConversations(data.conversations)

    setSelectedConversation((current) => {
      if (!current) return null

      return (
        data.conversations.find(
          (item) => item.conversation_id === current.conversation_id
        ) ?? current
      )
    })
  }

  // Poll call invitations independently of the currently selected workspace view.
  useEffect(() => {
    let active = true
    let inFlight = false

    async function refreshCalls() {
      if (inFlight) return
      inFlight = true

      try {
        const data = await apiRequest<{ calls: CallRecord[] }>(
          '/api/v1/calls/incoming'
        )
        if (active) setIncomingCalls(data.calls)
      } catch {
        // Preserve the last successful invitation list during temporary failures.
      }

      if (active && selectedConversationId) {
        try {
          const callData = await apiRequest<{ calls: CallRecord[] }>(
            `/api/v1/calls/conversations/${selectedConversationId}`
          )
          if (active) {
            setConversationCalls(
              callData.calls.filter((call) =>
                ['missed', 'rejected', 'cancelled', 'ended'].includes(call.status)
              )
            )
          }
        } catch {
          // Keep the last successful call history during temporary failures.
        }
      }
      if (active && outgoingCall?.call_id) {
        try {
          const data = await apiRequest<{ call: CallRecord }>(
            `/api/v1/calls/${outgoingCall.call_id}`
          )
          if (active && data.call.status !== 'ringing') {
            setOutgoingCall(null)
            if (data.call.status === 'accepted') {
              setActiveCall(data.call)
              setCallNotice(
                'The call was accepted. Connecting audio/video…'
              )
            } else {
              setCallNotice(
                `The call invitation ${data.call.status}.`
              )
            }
          }
        } catch {
          // Keep the outgoing invitation visible if its status cannot be refreshed.
        }
      }

      if (active && activeCall?.call_id) {
        try {
          const data = await apiRequest<{ call: CallRecord }>(
            `/api/v1/calls/${activeCall.call_id}`
          )
          if (active && data.call.status !== 'accepted') {
            setActiveCall(null)
            setCallNotice(`The call ${data.call.status}.`)
          }
        } catch {
          // Retain the active call controls during temporary network failures.
        }
      }

      inFlight = false
    }

    void refreshCalls()
    const interval = window.setInterval(() => void refreshCalls(), 3000)

    return () => {
      active = false
      window.clearInterval(interval)
    }
  }, [outgoingCall?.call_id, activeCall?.call_id, selectedConversationId])

  // Load the user's inbox when the workspace opens.
  useEffect(() => {
    let active = true

    async function loadConversations() {
      setConversationLoading(true)
      setError('')

      try {
        const data = await apiRequest<{ conversations: Conversation[] }>(
          '/api/v1/messaging/conversations'
        )

        if (!active) return

        setConversations(data.conversations)

        const restoredConversationId = restoredConversationIdRef.current
        const restoredConversation = restoredConversationId
          ? data.conversations.find(
              (item) => item.conversation_id === restoredConversationId,
            ) ?? null
          : null

        setSelectedConversation(restoredConversation)
        restoredConversationIdRef.current = null
        setWorkspaceStateReady(true)
      } catch (err) {
        if (active) {
          setError(
            err instanceof Error
              ? err.message
              : 'Unable to load your conversations.'
          )
        }
      } finally {
        if (active) setConversationLoading(false)
      }
    }

    void loadConversations()

    return () => {
      active = false
    }
  }, [])

  // Search users by username prefix.
  useEffect(() => {
    const query = searchQuery.trim()
    const normalized = query.replace(/^@/, '')

    if (normalized.length < 2) return

    const controller = new AbortController()
    const timeout = window.setTimeout(async () => {
      setSearchLoading(true)
      setSearchError('')

      try {
        const params = new URLSearchParams({ query, limit: '20' })
        const data = await apiRequest<{ users: UserProfile[] }>(
          `/api/v1/messaging/users?${params.toString()}`,
          { signal: controller.signal }
        )

        setSearchResults(data.users)
      } catch (err) {
        if (!controller.signal.aborted) {
          setSearchError(
            err instanceof Error ? err.message : 'User search failed.'
          )
          setSearchResults([])
        }
      } finally {
        if (!controller.signal.aborted) setSearchLoading(false)
      }
    }, 250)

    return () => {
      window.clearTimeout(timeout)
      controller.abort()
    }
  }, [searchQuery])

  // Watch incoming messages across every conversation, independent of the open chat.
  useEffect(() => {
    let active = true

    async function pollIncomingMessages() {
      if (!active || incomingWatcherInFlightRef.current) return
      incomingWatcherInFlightRef.current = true

      try {
        const cursor = incomingCursorRef.current

        // Establish a starting point without notifying for historical messages.
        if (!cursor) {
          const baseline = await apiRequest<{
            server_time: string
            messages: IncomingMessage[]
          }>("/api/v1/messaging/incoming-messages")

          if (!active) return

          incomingCursorRef.current = {
            createdAt: baseline.server_time,
            messageId: "00000000-0000-0000-0000-000000000000",
          }
          return
        }

        const params = new URLSearchParams({
          after_created_at: cursor.createdAt,
          after_message_id: cursor.messageId,
        })

        const data = await apiRequest<{
          server_time: string
          messages: IncomingMessage[]
        }>(`/api/v1/messaging/incoming-messages?${params.toString()}`)

        if (!active || data.messages.length === 0) return

        if (
          notificationsEnabled &&
          notificationPermission === "granted" &&
          document.visibilityState === "hidden"
        ) {
          const latestIncoming = data.messages[data.messages.length - 1]

          try {
            new window.Notification(
              latestIncoming.sender_display_name || "New message",
              {
                body: latestIncoming.body.slice(0, 160),
                tag: `nowv-${latestIncoming.conversation_id}`,
              }
            )
          } catch {
            // Notification failures must not interrupt the global watcher.
          }
        }

        const latestMessage = data.messages[data.messages.length - 1]
        incomingCursorRef.current = {
          createdAt: latestMessage.created_at,
          messageId: latestMessage.message_id,
        }
      } catch {
        // Keep the cursor unchanged so a later poll can retry.
      } finally {
        incomingWatcherInFlightRef.current = false
      }
    }

    void pollIncomingMessages()

    const interval = window.setInterval(() => {
      void pollIncomingMessages()
    }, 5000)

    return () => {
      active = false
      window.clearInterval(interval)
    }
  }, [notificationsEnabled, notificationPermission])

  // Load history once, then fetch only messages changed since the last poll.
  useEffect(() => {
    if (!selectedConversationId) return

    shouldAutoScrollRef.current = true
    let active = true
    let firstLoad = true
    let requestInFlight = false
    let updateCursor = new Date().toISOString()
    let newestServerMessage: ChatMessage | null = null

    async function loadMessages() {
      if (!active || requestInFlight) return
      requestInFlight = true
      const isInitialLoad = firstLoad

      if (isInitialLoad) setMessagesLoading(true)

      try {
        if (isInitialLoad) {
          const data = await apiRequest<{ messages: ChatMessage[] }>(
            `/api/v1/messaging/conversations/${selectedConversationId}/messages`
          )
          if (!active) return

          const serverMessages = data.messages
          const serverMessageIds = new Set(
            serverMessages.map((message) => message.message_id)
          )

          const localPendingMessages = Array.from(
            pendingVoiceUploadsRef.current.values()
          )
            .filter((pending) => pending.conversationId === selectedConversationId)
            .map((pending) => pending.message)
            .filter((message) => !serverMessageIds.has(message.message_id))

          const localPendingTextMessages = pendingTextMessagesFor(
            selectedConversationId ?? '',
            selectedConversation?.other_user.nowv_id ?? '',
            serverMessages,
          )

          for (const message of serverMessages) {
            pendingProductShareMessagesRef.current.delete(message.message_id)
          }

          const pendingProductMessages = Array.from(
            pendingProductShareMessagesRef.current.values()
          ).filter(
            (message) =>
              message.conversation_id === selectedConversationId &&
              !serverMessageIds.has(message.message_id)
          )

          setMessages([
            ...serverMessages,
            ...localPendingMessages,
            ...localPendingTextMessages,
            ...pendingProductMessages,
          ])

          newestServerMessage = serverMessages.length
            ? serverMessages[serverMessages.length - 1]
            : null

          const latestUpdateTime = serverMessages.reduce(
            (latest, message) => {
              const timestamp = Date.parse(
                message.updated_at || message.created_at
              )
              return Number.isFinite(timestamp)
                ? Math.max(latest, timestamp)
                : latest
            },
            0
          )
          if (latestUpdateTime > 0) {
            updateCursor = new Date(Math.max(0, latestUpdateTime - 2000)).toISOString()
          }

          setError('')

          const newestMessageId = newestServerMessage?.message_id ?? ''
          if (
            lastReadMessageIdRef.current !== newestMessageId ||
            isInitialLoad
          ) {
            await apiRequest<void>(
              `/api/v1/messaging/conversations/${selectedConversationId}/read`,
              { method: 'POST' }
            )
            if (!active) return

            lastReadMessageIdRef.current = newestMessageId
            setConversations((current) =>
              current.map((item) =>
                item.conversation_id === selectedConversationId
                  ? { ...item, unread_count: 0 }
                  : item
              )
            )
            setSelectedConversation((current) =>
              current?.conversation_id === selectedConversationId
                ? { ...current, unread_count: 0 }
                : current
            )
          }
        } else {
          const params = new URLSearchParams({ since: updateCursor })
          const data = await apiRequest<{
            server_time: string
            messages: ChatMessage[]
          }>(
            `/api/v1/messaging/conversations/${selectedConversationId}/message-updates?${params.toString()}`
          )
          if (!active) return

          const serverTime = Date.parse(data.server_time)
          if (Number.isFinite(serverTime)) {
            updateCursor = new Date(Math.max(0, serverTime - 2000)).toISOString()
          }

          if (data.messages.length > 0) {
            for (const message of data.messages) {
              pendingProductShareMessagesRef.current.delete(message.message_id)

              if (
                !newestServerMessage ||
                Date.parse(message.created_at) >
                  Date.parse(newestServerMessage.created_at) ||
                (
                  message.created_at === newestServerMessage.created_at &&
                  message.message_id > newestServerMessage.message_id
                )
              ) {
                newestServerMessage = message
              }
            }

            setMessages((current) => {
              const merged = new Map(
                current.map((message) => [message.message_id, message])
              )
              for (const message of data.messages) {
                merged.set(message.message_id, message)
              }
              return Array.from(merged.values()).sort((a, b) => {
                const timeDifference =
                  Date.parse(a.created_at) - Date.parse(b.created_at)
                return timeDifference || a.message_id.localeCompare(b.message_id)
              })
            })

            const newestMessageId = newestServerMessage?.message_id ?? ''
            if (
              newestMessageId &&
              lastReadMessageIdRef.current !== newestMessageId
            ) {
              await apiRequest<void>(
                `/api/v1/messaging/conversations/${selectedConversationId}/read`,
                { method: 'POST' }
              )
              if (!active) return

              lastReadMessageIdRef.current = newestMessageId
              setConversations((current) =>
                current.map((item) =>
                  item.conversation_id === selectedConversationId
                    ? { ...item, unread_count: 0 }
                    : item
                )
              )
              setSelectedConversation((current) =>
                current?.conversation_id === selectedConversationId
                  ? { ...current, unread_count: 0 }
                  : current
              )
            }
          }
        }
      } catch (err) {
        if (active && isInitialLoad) {
          setError(
            err instanceof Error ? err.message : 'Unable to load messages.'
          )
        }
      } finally {
        if (active && isInitialLoad) {
          setMessagesLoading(false)
          firstLoad = false
        }
        requestInFlight = false
      }

      // Call history is loaded once per conversation, not on every message poll.
      if (active && isInitialLoad) {
        try {
          const callData = await apiRequest<{ calls: CallRecord[] }>(
            `/api/v1/calls/conversations/${selectedConversationId}`
          )
          if (active) {
            setConversationCalls(
              callData.calls.filter((call) =>
                ['missed', 'rejected', 'cancelled', 'ended'].includes(call.status)
              )
            )
          }
        } catch {
          // Keep the chat usable if call history is temporarily unavailable.
        }
      }
    }

    void loadMessages()
    const interval = window.setInterval(() => {
      void loadMessages()
    }, 5000)

    return () => {
      active = false
      window.clearInterval(interval)
    }
  }, [
    selectedConversationId,
    selectedConversation?.other_user.nowv_id,
    selectedConversation?.other_user.display_name,
  ])
  // Poll the other participant's typing status while this chat is open.
  useEffect(() => {
    if (!selectedConversationId) return

    const conversationId = selectedConversationId
    let active = true

    async function refreshPeerTyping() {
      try {
        const result = await apiRequest<{ is_typing: boolean }>(
          `/api/v1/messaging/conversations/${selectedConversationId}/typing`,
        )
        if (active) {
          setPeerTyping({
            conversationId,
            isTyping: result.is_typing,
          })
        }
      } catch {
        if (active) {
          setPeerTyping({
            conversationId,
            isTyping: false,
          })
        }
      }
    }

    void refreshPeerTyping()
    const interval = window.setInterval(() => {
      void refreshPeerTyping()
    }, 2000)

    return () => {
      active = false
      window.clearInterval(interval)
    }
  }, [selectedConversationId])

  // Start restored conversations at the latest message. After that,
  // follow updates only while the reader remains near the bottom.
  useEffect(() => {
    const container = messagesContainerRef.current
    if (
      !container ||
      !selectedConversationId ||
      messagesLoading ||
      !shouldAutoScrollRef.current
    ) {
      return
    }

    container.scrollTop = container.scrollHeight
  }, [messages, messagesLoading, selectedConversationId])

  // Fetch authenticated image/video previews without exposing storage paths.
  useEffect(() => {
    let active = true
    const previewMessages = messages.filter(
      (message) =>
        message.message_type === 'attachment' &&
        (message.attachment_kind === 'photo' || message.attachment_kind === 'video')
    )

    for (const message of previewMessages) {
      const messageId = message.message_id
      if (
        attachmentPreviewUrlsRef.current[messageId] ||
        attachmentPreviewLoadingRef.current.has(messageId)
      ) continue

      attachmentPreviewLoadingRef.current.add(messageId)
      void (async () => {
        try {
          const response = await fetch(
            `/api/v1/messaging/conversations/${message.conversation_id}/messages/${messageId}/attachment`,
            { credentials: 'include' }
          )
          if (!response.ok) throw new Error('Preview unavailable.')
          const blob = await response.blob()
          const url = URL.createObjectURL(blob)
          if (!active) {
            URL.revokeObjectURL(url)
            return
          }
          attachmentPreviewUrlsRef.current[messageId] = url
          setAttachmentPreviewUrls((current) => ({ ...current, [messageId]: url }))
        } catch {
          // The download link remains available when a preview cannot load.
        } finally {
          attachmentPreviewLoadingRef.current.delete(messageId)
        }
      })()
    }

    return () => {
      active = false
    }
  }, [messages])

  async function startConversation(user: UserProfile): Promise<Conversation | null> {
    setCreatingConversation(true)
    setError('')

    try {
      const data = await apiRequest<{ conversation: Conversation }>(
        '/api/v1/messaging/conversations',
        {
          method: 'POST',
          body: JSON.stringify({ other_user_id: user.nowv_id }),
        }
      )

      setMessages([])
      setConversationCalls([])
      setSelectedConversation(data.conversation)
      setSearchQuery('')
      setSearchResults([])
      setMarketplaceProductId(null)
      setView('chats')
      await refreshConversations()
      return data.conversation
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : 'Unable to start this conversation.'
      )
      return null
    } finally {
      setCreatingConversation(false)
    }
  }

  async function messageSellerWithProduct(
    seller: MarketplaceSeller,
    productId: string,
  ) {
    const conversation = await startConversation({
      nowv_id: seller.user_id,
      username: seller.username,
      display_name: seller.display_name,
      preferred_lang: currentUser.preferred_lang,
    })
    if (!conversation) return

    setError('')
    try {
      const data = await apiRequest<{ message: ChatMessage }>(
        `/api/v1/messaging/conversations/${conversation.conversation_id}/product-shares`,
        {
          method: 'POST',
          body: JSON.stringify({ product_id: productId }),
        },
      )
      pendingProductShareMessagesRef.current.set(
        data.message.message_id,
        data.message,
      )
      setMessages((current) => {
        if (current.some((item) => item.message_id === data.message.message_id)) {
          return current
        }
        return [...current, data.message]
      })
      await refreshConversations()
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : 'The chat opened, but the product could not be shared.',
      )
    }
  }

  async function saveProfile(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (profileSaving) return

    setProfileSaving(true)
    setProfileError('')
    setProfileMessage('')

    try {
      const data = await apiRequest<{ user: CurrentUser }>(
        '/api/v1/auth/profile',
        {
          method: 'PATCH',
          body: JSON.stringify({
            display_name: profileDisplayName,
            preferred_lang: profilePreferredLang,
          }),
        }
      )

      onUpdateCurrentUser(data.user)
      setProfileDisplayName(data.user.display_name)
      setProfilePreferredLang(data.user.preferred_lang)
      setProfileMessage('Your profile has been updated.')
    } catch (err) {
      setProfileError(
        err instanceof Error ? err.message : 'Unable to update your profile.'
      )
    } finally {
      setProfileSaving(false)
    }
  }

  function openMessageMenu(messageId: string) {
    setContextMenuMessageId(messageId)
  }

  function clearMessageLongPress() {
    if (messageLongPressTimerRef.current !== null) {
      clearTimeout(messageLongPressTimerRef.current)
      messageLongPressTimerRef.current = null
    }
  }

  async function copyMessage(message: ChatMessage) {
    const text = message.body || message.attachment_caption || message.attachment_filename || ''
    if (!text) return
    try {
      await navigator.clipboard.writeText(text)
      setContextMenuMessageId(null)
    } catch {
      setError('Unable to copy this message.')
    }
  }

  function beginReply(message: ChatMessage) {
    setReplyingTo(message)
    setEditingMessageId(null)
    setDraft('')
    setForwardingMessage(null)
    setContextMenuMessageId(null)
  }

  function beginEdit(message: ChatMessage) {
    setEditingMessageId(message.message_id)
    setReplyingTo(null)
    setForwardingMessage(null)
    setDraft(message.body)
    setContextMenuMessageId(null)
  }

  async function deleteMessage(message: ChatMessage) {
    if (!selectedConversation) return
    if (!window.confirm(
      'Delete this message for everyone? Both participants will see that the message was deleted.',
    )) return
    try {
      const data = await apiRequest<{
        message: { message_id: string; deleted_at: string }
      }>(
        `/api/v1/messaging/conversations/${selectedConversation.conversation_id}/messages/${message.message_id}`,
        { method: 'DELETE' },
      )
      setMessages((current) =>
        current.map((item) =>
          item.message_id === message.message_id
            ? {
                ...item,
                body: 'This message was deleted',
                deleted_at: data.message.deleted_at,
                translated_text: null,
                transcription: null,
                attachment_caption: null,
                attachment_filename: null,
              }
            : item,
        ),
      )
      setContextMenuMessageId(null)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to delete this message.')
    }
  }

  async function deleteMessageForMe(message: ChatMessage) {
    if (!selectedConversation) return
    if (!window.confirm(
      'Delete this message from your chat? The other participant will still see it.',
    )) return
    try {
      await apiRequest(
        `/api/v1/messaging/conversations/${selectedConversation.conversation_id}/messages/${message.message_id}/me`,
        { method: 'DELETE' },
      )
      setMessages((current) =>
        current.filter((item) => item.message_id !== message.message_id),
      )
      setContextMenuMessageId(null)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to hide this message.')
    }
  }

  async function deleteConversationForMe(conversation: Conversation) {
    if (!window.confirm(
      'Delete this chat from your account? The other participant will keep the conversation.',
    )) return
    try {
      await apiRequest(
        `/api/v1/messaging/conversations/${conversation.conversation_id}`,
        { method: 'DELETE' },
      )
      setConversations((current) =>
        current.filter(
          (item) => item.conversation_id !== conversation.conversation_id,
        ),
      )
      if (selectedConversationId === conversation.conversation_id) {
        setSelectedConversation(null)
        setMessages([])
        setConversationCalls([])
        setMarketplaceProductId(null)
        setReplyingTo(null)
        setForwardingMessage(null)
        setEditingMessageId(null)
        setDraft('')
        setContextMenuMessageId(null)
        setView('chats')
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to delete this chat.')
    }
  }

  async function changeMessageReaction(message: ChatMessage, emoji: string, remove = false) {
    if (!selectedConversation) return
    try {
      await apiRequest(
        `/api/v1/messaging/conversations/${selectedConversation.conversation_id}/messages/${message.message_id}/reactions`,
        {
          method: remove ? 'DELETE' : 'POST',
          body: JSON.stringify({ emoji }),
        },
      )
      setContextMenuMessageId(null)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to update reaction.')
    }
  }

  async function forwardMessageTo(message: ChatMessage, target: Conversation) {
    if (message.message_type !== 'text' || message.deleted_at) return
    try {
      await apiRequest(
        `/api/v1/messaging/conversations/${target.conversation_id}/messages`,
        {
          method: 'POST',
          body: JSON.stringify({
            body: message.body,
            source_language: currentUser.preferred_lang,
            forwarded_from_message_id: message.message_id,
          }),
        },
      )
      await refreshConversations()
      setForwardingMessage(null)
      setForwardSuccess(`Forwarded to ${target.other_user.display_name}.`)
      setError('')
    } catch (err) {
      setForwardSuccess('')
      setError(err instanceof Error ? err.message : 'Unable to forward this message.')
    }
  }

  function stopTypingStatus(conversationId?: string) {
    const activeConversationId = typingConversationRef.current
    if (
      !activeConversationId ||
      (conversationId && activeConversationId !== conversationId)
    ) return

    if (typingHeartbeatRef.current !== null) {
      window.clearInterval(typingHeartbeatRef.current)
      typingHeartbeatRef.current = null
    }
    if (typingIdleTimeoutRef.current !== null) {
      window.clearTimeout(typingIdleTimeoutRef.current)
      typingIdleTimeoutRef.current = null
    }

    typingConversationRef.current = null

    void apiRequest<void>(
      `/api/v1/messaging/conversations/${activeConversationId}/typing`,
      {
        method: 'POST',
        body: JSON.stringify({ is_typing: false }),
      },
    ).catch(() => undefined)
  }

  function indicateTyping(conversationId: string) {
    if (typingConversationRef.current !== conversationId) {
      stopTypingStatus()
      typingConversationRef.current = conversationId

      void apiRequest<void>(
        `/api/v1/messaging/conversations/${conversationId}/typing`,
        {
          method: 'POST',
          body: JSON.stringify({ is_typing: true }),
        },
      ).catch(() => undefined)

      typingHeartbeatRef.current = window.setInterval(() => {
        if (typingConversationRef.current !== conversationId) return

        void apiRequest<void>(
          `/api/v1/messaging/conversations/${conversationId}/typing`,
          {
            method: 'POST',
            body: JSON.stringify({ is_typing: true }),
          },
        ).catch(() => undefined)
      }, 2500)
    }

    if (typingIdleTimeoutRef.current !== null) {
      window.clearTimeout(typingIdleTimeoutRef.current)
    }

    typingIdleTimeoutRef.current = window.setTimeout(() => {
      stopTypingStatus(conversationId)
    }, 4500)
  }

  function pendingTextMessagesFor(
    conversationId: string,
    otherUserId: string,
    serverMessages: ChatMessage[],
  ): ChatMessage[] {
    const pendingMessages: ChatMessage[] = []

    for (const [localId, pending] of pendingTextMessagesRef.current) {
      if (pending.conversationId !== conversationId) continue

      const localTimestamp = Date.parse(pending.message.created_at)
      const matchingServerMessage = otherUserId
        ? serverMessages.find((message) => {
            const serverTimestamp = Date.parse(message.created_at)
            return (
              message.sender_id !== otherUserId &&
              message.message_type === 'text' &&
              message.body === pending.body &&
              Number.isFinite(localTimestamp) &&
              Number.isFinite(serverTimestamp) &&
              Math.abs(serverTimestamp - localTimestamp) < 30000
            )
          })
        : undefined

      if (matchingServerMessage) {
        pendingTextMessagesRef.current.delete(localId)
      } else {
        pendingMessages.push(pending.message)
      }
    }

    return pendingMessages
  }

  async function sendPendingTextMessage(localMessageId: string) {
    const pending = pendingTextMessagesRef.current.get(localMessageId)
    if (!pending || pending.inFlight) return

    pending.inFlight = true
    pending.message = { ...pending.message, send_status: 'sending' }
    setMessages((current) =>
      current.map((message) =>
        message.message_id === localMessageId ? pending.message : message,
      ),
    )
    setSending(true)
    setError('')

    try {
      const data = await apiRequest<{ message: ChatMessage }>(
        `/api/v1/messaging/conversations/${pending.conversationId}/messages`,
        {
          method: 'POST',
          body: JSON.stringify({
            body: pending.body,
            source_language: pending.sourceLanguage,
            ...(pending.replyToMessageId
              ? { reply_to_message_id: pending.replyToMessageId }
              : {}),
          }),
        },
      )

      pendingTextMessagesRef.current.delete(localMessageId)
      setMessages((current) => {
        const hadLocalMessage = current.some(
          (message) => message.message_id === localMessageId,
        )
        const withoutLocal = current.filter(
          (message) => message.message_id !== localMessageId,
        )

        if (!hadLocalMessage) return current
        if (
          withoutLocal.some(
            (message) => message.message_id === data.message.message_id,
          )
        ) {
          return withoutLocal
        }
        return [...withoutLocal, data.message]
      })

      try {
        await refreshConversations()
      } catch {
        // The message is saved; a refresh failure must not mark it unsent.
      }
    } catch {
      const stillPending = pendingTextMessagesRef.current.get(localMessageId)
      if (stillPending) {
        stillPending.inFlight = false
        stillPending.message = {
          ...stillPending.message,
          send_status: 'failed',
        }
        setMessages((current) =>
          current.map((message) =>
            message.message_id === localMessageId
              ? stillPending.message
              : message,
          ),
        )
      }
    } finally {
      setSending(false)
    }
  }

  async function sendMessage(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const body = draft.trim()
    if (!body || !selectedConversation || sending) return

    const conversationId = selectedConversation.conversation_id
    stopTypingStatus(conversationId)

    if (editingMessageId) {
      setSending(true)
      setError('')
      try {
        const data = await apiRequest<{ message: ChatMessage }>(
          `/api/v1/messaging/conversations/${conversationId}/messages/${editingMessageId}`,
          {
            method: 'PATCH',
            body: JSON.stringify({ body }),
          },
        )
        setMessages((current) =>
          current.map((item) =>
            item.message_id === editingMessageId ? data.message : item,
          ),
        )
        setEditingMessageId(null)
        setDraft('')
      } catch (err) {
        setError(err instanceof Error ? err.message : 'Unable to update your message.')
      } finally {
        setSending(false)
      }
      return
    }

    const localMessageId = `local-text-${Date.now()}-${Math.random().toString(36).slice(2)}`
    const replyToMessageId = replyingTo?.message_id ?? null
    const optimisticMessage: ChatMessage = {
      message_id: localMessageId,
      conversation_id: conversationId,
      sender_id: '__nowv_local_pending__',
      body,
      created_at: new Date().toISOString(),
      message_type: 'text',
      source_language: currentUser.preferred_lang,
      send_status: 'sending',
      ...(replyingTo
        ? {
            reply_preview: {
              available: true,
              message_id: replyingTo.message_id,
              sender_id: replyingTo.sender_id,
              body: replyingTo.body,
              message_type: replyingTo.message_type,
            },
          }
        : {}),
    }

    pendingTextMessagesRef.current.set(localMessageId, {
      body,
      conversationId,
      sourceLanguage: currentUser.preferred_lang,
      replyToMessageId,
      message: optimisticMessage,
      inFlight: false,
    })

    setMessages((current) => [...current, optimisticMessage])
    setDraft('')
    setReplyingTo(null)
    void sendPendingTextMessage(localMessageId)
  }

  function selectAttachment(event: ChangeEvent<HTMLInputElement>) {
    const file = event.currentTarget.files?.[0]
    event.currentTarget.value = ''
    if (!file) return

    if (file.size < 1 || file.size > 50 * 1024 * 1024) {
      setError('Choose a file between 1 byte and 50 MB.')
      return
    }

    setError('')
    setSelectedAttachment(file)
    setAttachmentCaption('')
    setAttachmentUploadFailed(false)
  }

  async function sendAttachment() {
    if (!selectedAttachment || !selectedConversation || attachmentSending) return

    const file = selectedAttachment
    const conversationId = selectedConversation.conversation_id
    const controller = new AbortController()
    attachmentUploadControllerRef.current = controller

    setAttachmentSending(true)
    setAttachmentUploadFailed(false)
    setError('')

    try {
      const form = new FormData()
      form.append('attachment', file, file.name)
      if (attachmentCaption.trim()) {
        form.append('caption', attachmentCaption.trim())
      }
      form.append('source_language', currentUser.preferred_lang)

      const data = await apiRequest<{ message: ChatMessage }>(
        `/api/v1/messaging/conversations/${conversationId}/attachments`,
        { method: 'POST', body: form, signal: controller.signal }
      )

      setMessages((current) => {
        if (current.some((item) => item.message_id === data.message.message_id)) {
          return current
        }
        return [...current, data.message]
      })
      setSelectedAttachment(null)
      setAttachmentCaption('')
      setAttachmentUploadFailed(false)
      if (attachmentInputRef.current) attachmentInputRef.current.value = ''
      await refreshConversations()
    } catch (err) {
      if (!controller.signal.aborted) {
        setAttachmentUploadFailed(true)
        setError(
          err instanceof Error ? err.message : 'Unable to send attachment.'
        )
      }
    } finally {
      if (attachmentUploadControllerRef.current === controller) {
        attachmentUploadControllerRef.current = null
        setAttachmentSending(false)
      }
    }
  }

  function cancelAttachmentUpload() {
    const controller = attachmentUploadControllerRef.current
    attachmentUploadControllerRef.current = null
    controller?.abort()
    setAttachmentSending(false)
    setSelectedAttachment(null)
    setAttachmentCaption('')
    setAttachmentUploadFailed(false)
    setError('')
    if (attachmentInputRef.current) attachmentInputRef.current.value = ''
  }
  function stopVoiceRecording() {
    const recorder = mediaRecorderRef.current
    if (recorder && recorder.state === 'recording') {
      recorder.stop()
    }
  }

  async function speakTranslation(message: ChatMessage) {
    if (!message.translated_text?.trim()) return

    const previous = translationAudioRef.current
    previous.controller?.abort()
    previous.audio?.pause()
    if (previous.objectUrl) URL.revokeObjectURL(previous.objectUrl)

    const controller = new AbortController()
    translationAudioRef.current = {
      audio: null,
      objectUrl: null,
      controller,
    }
    setError('')

    const audioPath =
      message.message_type === 'voice'
        ? 'translated-audio'
        : message.message_type === 'text'
          ? 'translated-text-audio'
          : null
    if (!audioPath) return
    const endpoint =
      `/api/v1/messaging/conversations/${message.conversation_id}` +
      `/messages/${message.message_id}/${audioPath}`

    try {
      const response = await fetch(endpoint, {
        credentials: 'include',
        signal: controller.signal,
      })

      if (!response.ok) {
        const data: unknown = await response.json().catch(() => null)
        throw new Error(apiError(data, 'Unable to load translation audio.'))
      }

      const audioBlob = await response.blob()
      if (controller.signal.aborted) return
      if (!audioBlob.size) {
        throw new Error('The translation audio is empty.')
      }

      const objectUrl = URL.createObjectURL(audioBlob)
      const audio = new Audio(objectUrl)
      translationAudioRef.current = {
        audio,
        objectUrl,
        controller,
      }

      const releasePlayback = () => {
        const current = translationAudioRef.current
        if (current.audio !== audio) return
        audio.pause()
        URL.revokeObjectURL(objectUrl)
        translationAudioRef.current = {
          audio: null,
          objectUrl: null,
          controller: null,
        }
      }

      audio.addEventListener('ended', releasePlayback, { once: true })
      audio.addEventListener('error', releasePlayback, { once: true })

      try {
        await audio.play()
      } catch {
        releasePlayback()
        throw new Error('Unable to play the translated audio on this device.')
      }
    } catch (cause) {
      if (controller.signal.aborted) return
      setError(
        cause instanceof Error
          ? cause.message
          : 'Unable to play this translation. Please try again.'
      )
      const current = translationAudioRef.current
      if (current.controller === controller) {
        current.audio?.pause()
        if (current.objectUrl) URL.revokeObjectURL(current.objectUrl)
        translationAudioRef.current = {
          audio: null,
          objectUrl: null,
          controller: null,
        }
      }
    }
  }

  function cancelVoiceUpload(localMessageId: string) {
    const active = voiceUploadControllerRef.current
    if (active?.messageId === localMessageId) {
      active.controller.abort()
    }
  }

  async function uploadVoiceMessage(localMessageId: string) {
    const pending = pendingVoiceUploadsRef.current.get(localMessageId)
    if (!pending || voiceSending) return

    const controller = new AbortController()
    voiceUploadControllerRef.current = {
      messageId: localMessageId,
      controller,
    }

    pending.message = {
      ...pending.message,
      upload_status: 'uploading',
    }

    setMessages((current) =>
      current.map((message) =>
        message.message_id === localMessageId ? pending.message : message
      )
    )

    setVoiceSending(true)
    setError('')

    try {
      const extensions: Record<string, string> = {
        'audio/webm': 'webm',
        'audio/ogg': 'ogg',
        'audio/mp4': 'mp4',
        'audio/wav': 'wav',
      }

      const form = new FormData()
      form.append(
        'audio',
        pending.blob,
        `voice-note.${extensions[pending.mimeType]}`
      )
      form.append('duration_ms', String(pending.durationMs))
      form.append('source_language', pending.sourceLanguage)

      const data = await apiRequest<{ message: ChatMessage }>(
        `/api/v1/messaging/conversations/${pending.conversationId}/voice`,
        { method: 'POST', body: form, signal: controller.signal }
      )

      pendingVoiceUploadsRef.current.delete(localMessageId)
      URL.revokeObjectURL(pending.localAudioUrl)

      setMessages((current) => {
        if (selectedConversationId !== pending.conversationId) return current

        const withoutPending = current.filter(
          (message) => message.message_id !== localMessageId
        )

        if (
          withoutPending.some(
            (message) => message.message_id === data.message.message_id
          )
        ) {
          return withoutPending
        }

        return [...withoutPending, data.message]
      })

      try {
        await refreshConversations()
      } catch {
        // Inbox counts can refresh later.
      }
    } catch (err) {
      const retained = pendingVoiceUploadsRef.current.get(localMessageId)

      if (retained) {
        retained.message = {
          ...retained.message,
          upload_status: controller.signal.aborted ? 'cancelled' : 'failed',
        }

        setMessages((current) =>
          current.map((message) =>
            message.message_id === localMessageId ? retained.message : message
          )
        )
      }

      if (!controller.signal.aborted) {
        setError(
          err instanceof Error ? err.message : 'Unable to send voice message.'
        )
      }
    } finally {
      if (voiceUploadControllerRef.current?.controller === controller) {
        voiceUploadControllerRef.current = null
      }
      setVoiceSending(false)
    }
  }

  async function startVoiceRecording() {
    if (!selectedConversation || isRecording || voiceSending) return

    if (
      !navigator.mediaDevices?.getUserMedia ||
      typeof MediaRecorder === 'undefined'
    ) {
      setError('Voice recording is not supported by this browser.')
      return
    }

    setError('')

    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true })
      voiceStreamRef.current = stream

      const supportedTypes = [
        'audio/webm',
        'audio/ogg',
        'audio/mp4',
        'audio/wav',
      ]
      const preferredType = supportedTypes.find((type) =>
        MediaRecorder.isTypeSupported(type)
      )

      const recorder = preferredType
        ? new MediaRecorder(stream, { mimeType: preferredType })
        : new MediaRecorder(stream)

      const mimeType = (recorder.mimeType || preferredType || '')
        .split(';')[0]
        .trim()

      if (!supportedTypes.includes(mimeType)) {
        stream.getTracks().forEach((track) => track.stop())
        voiceStreamRef.current = null
        throw new Error('Your browser does not support an accepted audio format.')
      }

      audioChunksRef.current = []
      mediaRecorderRef.current = recorder

      recorder.onstart = () => {
        recordingStartedAtRef.current = Date.now()
      }

      recorder.ondataavailable = (event) => {
        if (event.data.size > 0) audioChunksRef.current.push(event.data)
      }

      recorder.onerror = () => {
        setError('Voice recording failed. Please try again.')
        setIsRecording(false)
        stream.getTracks().forEach((track) => track.stop())
        voiceStreamRef.current = null
      }

      recorder.onstop = () => {
        if (recordingLimitRef.current !== null) {
          window.clearTimeout(recordingLimitRef.current)
          recordingLimitRef.current = null
        }

        const duration = Math.max(
          1,
          Math.min(180000, Date.now() - recordingStartedAtRef.current)
        )
        const blob = new Blob(audioChunksRef.current, { type: mimeType })
        audioChunksRef.current = []

        stream.getTracks().forEach((track) => track.stop())
        voiceStreamRef.current = null
        setIsRecording(false)

        if (blob.size === 0) {
          setError('The voice recording was empty.')
          return
        }

        const localMessageId =
          `local-voice-${Date.now()}-${Math.random().toString(36).slice(2)}`
        const localAudioUrl = URL.createObjectURL(blob)

        const optimisticMessage: ChatMessage = {
          message_id: localMessageId,
          conversation_id: selectedConversation.conversation_id,
          sender_id: '__nowv_local_pending__',
          body: '',
          created_at: new Date().toISOString(),
          message_type: 'voice',
          audio_duration_ms: duration,
          source_language: currentUser.preferred_lang,
          upload_status: 'uploading',
          local_audio_url: localAudioUrl,
        }

        pendingVoiceUploadsRef.current.set(localMessageId, {
          blob,
          durationMs: duration,
          mimeType,
          conversationId: selectedConversation.conversation_id,
          sourceLanguage: currentUser.preferred_lang,
          localAudioUrl,
          message: optimisticMessage,
        })

        setMessages((current) => [...current, optimisticMessage])
        void uploadVoiceMessage(localMessageId)
      }

      recorder.start(250)
      setIsRecording(true)

      recordingLimitRef.current = window.setTimeout(() => {
        if (recorder.state === 'recording') recorder.stop()
      }, 180000)
    } catch (err) {
      voiceStreamRef.current?.getTracks().forEach((track) => track.stop())
      voiceStreamRef.current = null
      setIsRecording(false)
      setError(
        err instanceof Error
          ? err.message
          : 'Unable to access your microphone.'
      )
    }
  }

  async function startCall(callType: 'voice' | 'video') {
    if (!selectedConversation || callActionBusy || outgoingCall || activeCall) return

    setCallActionBusy(true)
    setCallNotice('')

    try {
      const data = await apiRequest<{ call: CallRecord }>('/api/v1/calls', {
        method: 'POST',
        body: JSON.stringify({
          conversation_id: selectedConversation.conversation_id,
          call_type: callType,
        }),
      })
      setOutgoingCall(data.call)
      setCallNotice(
        `${callType === 'voice' ? 'Voice' : 'Video'} call invitation sent.`
      )
    } catch (err) {
      setCallNotice(
        err instanceof Error ? err.message : 'Unable to start the call.'
      )
    } finally {
      setCallActionBusy(false)
    }
  }

  async function respondToCall(call: CallRecord, action: 'accept' | 'reject') {
    if (callActionBusy || (action === 'accept' && (activeCall || outgoingCall))) return

    setCallActionBusy(true)
    setCallNotice('')

    try {
      const data = await apiRequest<{ call: CallRecord }>(
        `/api/v1/calls/${call.call_id}/${action}`,
        { method: 'POST' }
      )

      setIncomingCalls((current) =>
        current.filter((item) => item.call_id !== call.call_id)
      )

      if (action === 'accept' && data.call.status === 'accepted') {
        setActiveCall(data.call)
        setCallNotice('Call accepted. Connecting audio/video…')
      } else if (action === 'accept') {
        setCallNotice(`Call invitation ${data.call.status}.`)
      } else if (data.call.status === 'rejected') {
        setCallNotice('Call declined.')
      } else {
        setCallNotice(`Call invitation ${data.call.status}.`)
      }

      if (data.call.status === 'accepted') {
        setOutgoingCall(null)
      }
    } catch (err) {
      setCallNotice(
        err instanceof Error ? err.message : 'Unable to update the call.'
      )

      // Recover the actual server state if the response was lost or rejected.
      try {
        const [latestCalls, latestCall] = await Promise.all([
          apiRequest<{ calls: CallRecord[] }>('/api/v1/calls/incoming'),
          apiRequest<{ call: CallRecord }>(`/api/v1/calls/${call.call_id}`),
        ])

        setIncomingCalls(latestCalls.calls)

        if (action === 'accept' && latestCall.call.status === 'accepted') {
          setActiveCall(latestCall.call)
          setCallNotice('Call accepted. Connecting audio/video…')
        } else if (latestCall.call.status !== 'ringing') {
          setCallNotice(`Call invitation ${latestCall.call.status}.`)
        }
      } catch {
        // Keep the last known invitation list if the refresh also fails.
      }
    } finally {
      setCallActionBusy(false)
    }
  }

  async function cancelOutgoingCall() {
    if (!outgoingCall || callActionBusy) return

    setCallActionBusy(true)
    try {
      await apiRequest<{ call: CallRecord }>(
        `/api/v1/calls/${outgoingCall.call_id}/cancel`,
        { method: 'POST' }
      )
      setOutgoingCall(null)
      setCallNotice('Call invitation cancelled.')
    } catch (err) {
      setCallNotice(
        err instanceof Error ? err.message : 'Unable to cancel the call.'
      )
    } finally {
      setCallActionBusy(false)
    }
  }

  async function endActiveCall() {
    if (!activeCall || callActionBusy) return

    setCallActionBusy(true)
    try {
      const data = await apiRequest<{ call: CallRecord }>(
        `/api/v1/calls/${activeCall.call_id}/end`,
        { method: 'POST' }
      )
      setActiveCall(null)
      setCallNotice(`Call ${data.call.status}.`)
    } catch (err) {
      setCallNotice(
        err instanceof Error ? err.message : 'Unable to end the call.'
      )
    } finally {
      setCallActionBusy(false)
    }
  }

  const showingSearch = (view === 'chats' || view === 'people') && searchQuery.trim().replace(/^@/, '').length >= 2

  return (
    <main className="flex h-dvh min-h-0 overflow-hidden bg-[#f7f7f5] pb-[calc(4.25rem+env(safe-area-inset-bottom))] text-[#171717] lg:pb-0">
      {(incomingCalls.length > 0 || outgoingCall || activeCall || callNotice) && (
        <div className={`fixed right-4 top-4 z-50 flex ${activeCall ? "w-[min(94vw,760px)]" : "w-[min(92vw,400px)]"} flex-col gap-3`}>
          {incomingCalls.map((call) => (
            <div
              key={call.call_id}
              className="overflow-hidden rounded-3xl border border-green-100 bg-white/95 p-5 shadow-[0_20px_60px_rgba(23,23,23,0.18)] backdrop-blur-xl"
            >
              <p className="text-[11px] font-bold uppercase tracking-[0.16em] text-[#075E46]">
                Incoming {call.call_type} call
              </p>
              <p className="mt-2 text-lg font-bold tracking-tight text-[#171717]">
                {call.caller_display_name || call.caller_username || 'NowV user'}
              </p>
              {call.caller_username && (
                <p className="text-xs font-medium text-gray-500">
                  @{call.caller_username}
                </p>
              )}
              <div className="mt-5 flex gap-3">
                <button
                  type="button"
                  disabled={callActionBusy || Boolean(activeCall) || Boolean(outgoingCall)}
                  onClick={() => void respondToCall(call, 'accept')}
                  className="flex-1 rounded-full bg-[#075E46] px-4 py-3 text-sm font-bold text-white shadow-md shadow-green-200 transition hover:bg-[#064E3B] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#15803D] focus-visible:ring-offset-2 disabled:cursor-not-allowed disabled:opacity-50"
                >
                  Accept
                </button>
                <button
                  type="button"
                  disabled={callActionBusy}
                  onClick={() => void respondToCall(call, 'reject')}
                  className="flex-1 rounded-full border border-gray-200 bg-white px-4 py-3 text-sm font-bold text-gray-700 transition hover:bg-gray-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-gray-300 focus-visible:ring-offset-2 disabled:cursor-not-allowed disabled:opacity-50"
                >
                  Decline
                </button>
              </div>
            </div>
          ))}

          {outgoingCall && (
            <div className="overflow-hidden rounded-3xl border border-green-100 bg-white/95 p-5 shadow-[0_20px_60px_rgba(23,23,23,0.18)] backdrop-blur-xl">
              <p className="text-base font-bold tracking-tight text-[#171717]">
                {outgoingCall.call_type === 'voice' ? 'Voice' : 'Video'} call invitation
              </p>
              <p className="mt-2 text-sm text-gray-500">
                Waiting for the other person to respond…
              </p>
              <button
                type="button"
                disabled={callActionBusy}
                onClick={() => void cancelOutgoingCall()}
                className="mt-4 w-full rounded-full border border-red-100 bg-red-50 px-4 py-3 text-sm font-bold text-red-600 transition hover:bg-red-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-red-300 focus-visible:ring-offset-2 disabled:cursor-not-allowed disabled:opacity-50"
              >
                Cancel call
              </button>
            </div>
          )}

          {activeCall && (
            <div className="overflow-hidden rounded-3xl border border-green-100 bg-white/95 p-5 shadow-[0_20px_60px_rgba(23,23,23,0.18)] backdrop-blur-xl">
              <p className="text-base font-bold tracking-tight text-[#171717]">
                {activeCall.call_type === 'voice' ? 'Voice' : 'Video'} call accepted
              </p>
              <Suspense fallback={<p className="mt-4 text-sm text-gray-500">Connecting call...</p>}>
                <LiveCallRoom
                  key={activeCall.call_id}
                  callId={activeCall.call_id}
                  callType={activeCall.call_type}
                  fetchAccess={fetchLiveKitAccess}
                />
              </Suspense>
              <button
                type="button"
                disabled={callActionBusy}
                onClick={() => void endActiveCall()}
                className="mt-4 w-full rounded-full bg-red-600 px-4 py-3 text-sm font-bold text-white shadow-md shadow-red-200 transition hover:bg-red-700 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-red-400 focus-visible:ring-offset-2 disabled:cursor-not-allowed disabled:opacity-50"
              >
                End call
              </button>
            </div>
          )}
          {callNotice && (
            <div
              role="status"
              className="rounded-2xl border border-gray-200 bg-white/95 px-4 py-3 text-sm font-medium text-gray-700 shadow-xl backdrop-blur-xl"
            >
              {callNotice}
              <button
                type="button"
                onClick={() => setCallNotice('')}
                aria-label="Dismiss call message"
                className="ml-3 font-semibold text-gray-400 hover:text-gray-700"
              >
                ×
              </button>
            </div>
          )}
        </div>
      )}
      {/* Main navigation */}
      <aside className="hidden w-[76px] shrink-0 flex-col items-center bg-[#171717] py-6 lg:flex">
        <NowVSymbol />
        <div className="mt-12 flex flex-col gap-3">
          <button
            type="button"
            onClick={() => {
              setMarketplaceProductId(null)
              setView('chats')
            }}
            aria-label="Chats"
            title="Chats"
            className={`flex h-11 w-11 items-center justify-center rounded-xl text-xl transition ${
              view === 'chats'
                ? 'bg-[#075E46] text-white'
                : 'text-white/55 hover:bg-white/10 hover:text-white'
            }`}
          >
            ▤
          </button>
          <button
            type="button"
            onClick={() => {
              setMarketplaceProductId(null)
              setView('people')
            }}
            aria-label="Find people"
            title="Find people"
            className={`flex h-11 w-11 items-center justify-center rounded-xl text-xl transition ${
              view === 'people'
                ? 'bg-[#075E46] text-white'
                : 'text-white/55 hover:bg-white/10 hover:text-white'
            }`}
          >
            ♙
          </button>
          <button
            type="button"
            onClick={() => {
              setSelectedConversation(null)
              setSearchQuery('')
              setView('marketplace')
            }}
            aria-label="Marketplace"
            title="Marketplace"
            className={`flex h-11 w-11 items-center justify-center rounded-xl text-xl transition ${
              view === 'marketplace'
                ? 'bg-[#075E46] text-white'
                : 'text-white/55 hover:bg-white/10 hover:text-white'
            }`}
          >
            ▦
          </button>
          <button
            type="button"
            onClick={() => {
              setSelectedConversation(null)
              setSearchQuery('')
              setMarketplaceProductId(null)
              setView('shop')
            }}
            aria-label="My Shop"
            title="My Shop"
            className={`flex h-11 w-11 items-center justify-center rounded-xl text-xl transition ${
              view === 'shop'
                ? 'bg-[#075E46] text-white'
                : 'text-white/55 hover:bg-white/10 hover:text-white'
            }`}
          >
            ◈
          </button>
          <button
            type="button"
            onClick={() => {
              setMarketplaceProductId(null)
              setView('profile')
            }}
            aria-label="Profile"
            title="Profile"
            className={`flex h-11 w-11 items-center justify-center rounded-xl text-xl transition ${
              view === 'profile'
                ? 'bg-[#075E46] text-white'
                : 'text-white/55 hover:bg-white/10 hover:text-white'
            }`}
          >
            ⚙
          </button>
        </div>
        <button
          type="button"
          onClick={onLogout}
          disabled={isSubmitting}
          title="Sign out"
          aria-label="Sign out"
          className="mt-auto flex h-11 w-11 items-center justify-center rounded-xl text-xl text-white/55 transition hover:bg-white/10 hover:text-white disabled:opacity-40"
        >
          ↪
        </button>
      </aside>

      {/* Conversation list and search */}
      <section
        className={`w-full shrink-0 flex-col border-r border-gray-200 bg-white ${
          view === 'profile'
            ? 'lg:flex lg:w-full lg:border-r-0'
            : 'lg:flex lg:w-[340px] xl:w-[370px]'
        } ${
          view === 'profile'
            ? 'flex'
            : selectedConversation || view === 'marketplace'
              ? 'hidden'
              : view === 'shop'
                ? 'hidden lg:flex'
                : 'flex'
        }`}
      >
        <header className="border-b border-gray-100 px-5 pb-5 pt-6">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-3">
              <div className="sm:hidden">
                <NowVSymbol small />
              </div>
              <div>
                <p className="text-lg font-bold tracking-tight">NowV</p>
                <p className="text-xs text-gray-400">Your conversations</p>
              </div>
            </div>
            <span className="h-2.5 w-2.5 rounded-full bg-[#269B58]" />
          </div>

          <div className="mt-6 flex flex-wrap items-center justify-between gap-3">
            <h1 className="text-xl font-bold">
              {view === 'people'
                ? 'Find people'
                : view === 'profile'
                  ? 'Your profile'
                  : view === 'shop'
                    ? 'My Shop'
                    : view === 'marketplace'
                      ? 'Marketplace'
                      : 'Messages'}
            </h1>
            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                onClick={() => {
                  setSelectedConversation(null)
                  setSearchQuery('')
                  setView('marketplace')
                }}
                className={`rounded-lg px-3 py-2 text-xs font-semibold transition ${
                  view === 'marketplace'
                    ? 'bg-[#075E46] text-white'
                    : 'bg-green-50 text-[#075E46] hover:bg-green-100'
                }`}
              >
                Marketplace
              </button>
              <button
                type="button"
                onClick={() => {
                  setSelectedConversation(null)
                  setSearchQuery('')
                  setMarketplaceProductId(null)
                  setView('shop')
                }}
                className={`rounded-lg px-3 py-2 text-xs font-semibold transition ${
                  view === 'shop'
                    ? 'bg-[#075E46] text-white'
                    : 'bg-green-50 text-[#075E46] hover:bg-green-100'
                }`}
              >
                My Shop
              </button>
              <button
                type="button"
                onClick={() => {
                  setMarketplaceProductId(null)
                  setView('people')
                  setSearchQuery('')
                }}
                className="rounded-lg bg-green-50 px-3 py-2 text-xs font-semibold text-[#075E46] transition hover:bg-green-100"
              >
                + New chat
              </button>
            </div>
          </div>

          <label className="mt-4 flex items-center gap-2 rounded-xl bg-[#f5f5f4] px-3 py-3 focus-within:ring-2 focus-within:ring-[#15803D]/20">
            <span className="text-gray-400">⌕</span>
            <input
              type="search"
              value={searchQuery}
              onChange={(event) => {
                const value = event.target.value
                setSearchQuery(value)
                if (value.trim().replace(/^@/, '').length < 2) {
                  setSearchResults([])
                  setSearchError('')
                  setSearchLoading(false)
                }
              }}
              placeholder="Search by username"
              maxLength={24}
              className="min-w-0 flex-1 bg-transparent text-sm outline-none placeholder:text-gray-400"
            />
            {searchQuery && (
              <button
                type="button"
                onClick={() => setSearchQuery('')}
                className="text-xs text-gray-400 hover:text-gray-700"
                aria-label="Clear search"
              >
                ✕
              </button>
            )}
          </label>
        </header>

        <div className="min-h-0 flex-1 overflow-y-auto">
          {view === 'shop' ? (
            <div className="p-5">
              <p className="text-sm font-bold text-gray-900">Your seller account</p>
              <p className="mt-2 text-xs leading-5 text-gray-500">
                Apply to open your shop, check your verification status, or review seller applications if your account is authorized.
              </p>
            </div>
          ) : showingSearch ? (
            <div className="p-3">
              <p className="px-3 py-2 text-[11px] font-bold uppercase tracking-[0.16em] text-gray-400">
                Search results
              </p>
              {searchLoading && (
                <p className="px-3 py-5 text-sm text-gray-400">
                  Searching NowV...
                </p>
              )}
              {searchError && (
                <p role="alert" className="px-3 py-3 text-sm text-red-600">
                  {searchError}
                </p>
              )}
              {!searchLoading && !searchError && searchResults.length === 0 && (
                <p className="px-3 py-5 text-sm text-gray-400">
                  No matching users found.
                </p>
              )}
              {searchResults.map((user) => (
                <button
                  key={user.nowv_id}
                  type="button"
                  disabled={creatingConversation}
                  onClick={() => void startConversation(user)}
                  className="flex w-full items-center gap-3 rounded-xl p-3 text-left transition hover:bg-green-50 disabled:opacity-50"
                >
                  <div className="flex h-11 w-11 shrink-0 items-center justify-center rounded-full bg-[#171717] text-sm font-bold text-white">
                    {initials(user.display_name)}
                  </div>
                  <div className="min-w-0 flex-1">
                    <p className="truncate text-sm font-semibold text-gray-900">
                      {user.display_name}
                    </p>
                    <p className="mt-1 truncate text-xs text-gray-400">
                      {user.username ? `@${user.username}` : user.nowv_id}
                    </p>
                  </div>
                  <span className="text-lg text-[#075E46]">＋</span>
                </button>
              ))}
              {creatingConversation && (
                <p className="px-3 py-3 text-xs text-gray-400">
                  Opening conversation...
                </p>
              )}
            </div>
          ) : view === 'profile' ? (
            <div className="mx-auto w-full max-w-2xl p-4 sm:p-6">
              <div className="flex items-center gap-3 rounded-2xl bg-[#f7f7f5] p-4">
                <div className="flex h-12 w-12 items-center justify-center rounded-full bg-[#171717] font-bold text-white">
                  {initials(currentUser.display_name)}
                </div>
                <div className="min-w-0">
                  <p className="truncate text-sm font-bold">
                    {currentUser.display_name}
                  </p>
                  <p className="truncate text-xs text-gray-400">
                    {currentUser.username
                      ? `@${currentUser.username}`
                      : 'NowV member'}
                  </p>
                </div>
              </div>
              <form onSubmit={saveProfile} className="mt-5 space-y-4">
                <div>
                  <label
                    htmlFor="profile-display-name"
                    className="block text-xs font-semibold text-gray-500"
                  >
                    Display name
                  </label>
                  <input
                    id="profile-display-name"
                    type="text"
                    minLength={2}
                    maxLength={40}
                    required
                    value={profileDisplayName}
                    onChange={(event) =>
                      setProfileDisplayName(event.target.value)
                    }
                    className="mt-2 w-full rounded-xl border border-gray-200 bg-white px-3 py-3 text-sm outline-none focus:border-[#075E46]"
                  />
                </div>

                <div>
                  <p className="text-xs text-gray-400">Username</p>
                  <p className="mt-2 text-sm font-semibold">
                    {currentUser.username
                      ? `@${currentUser.username}`
                      : 'Not set'}
                  </p>
                  <p className="mt-1 text-xs text-gray-400">
                    Your username cannot be changed here.
                  </p>
                </div>

                <div>
                  <label
                    htmlFor="profile-preferred-language"
                    className="block text-xs font-semibold text-gray-500"
                  >
                    Preferred language
                  </label>
                  <select
                    id="profile-preferred-language"
                    required
                    value={profilePreferredLang}
                    onChange={(event) =>
                      setProfilePreferredLang(event.target.value)
                    }
                    className="mt-2 w-full rounded-xl border border-gray-200 bg-white px-3 py-3 text-sm outline-none focus:border-[#075E46]"
                  >
                    {!SUPPORTED_LANGUAGES.includes(
                      profilePreferredLang as (typeof SUPPORTED_LANGUAGES)[number]
                    ) && (
                      <option value={profilePreferredLang}>
                        {profilePreferredLang} (not supported for translation)
                      </option>
                    )}
                    {SUPPORTED_LANGUAGES.map((language) => (
                      <option key={language} value={language}>
                        {language}
                      </option>
                    ))}
                  </select>
                </div>

                {profileError && (
                  <p role="alert" className="text-sm text-red-600">
                    {profileError}
                  </p>
                )}

                {profileMessage && (
                  <p role="status" className="text-sm text-green-700">
                    {profileMessage}
                  </p>
                )}

                <button
                  type="submit"
                  disabled={profileSaving}
                  className="w-full rounded-xl bg-[#075E46] px-4 py-3 text-sm font-semibold text-white transition hover:bg-[#064E3B] disabled:cursor-not-allowed disabled:opacity-50"
                >
                  {profileSaving ? 'Saving...' : 'Save profile'}
                </button>
              </form>
              <div className="mt-6 rounded-xl bg-gray-50 p-4">
                <p className="text-sm font-semibold text-gray-800">
                  Message notifications
                </p>
                <p className="mt-1 text-xs text-gray-500">
                  {notificationPermission === 'unsupported'
                    ? 'Browser notifications are not supported.'
                    : notificationPermission === 'denied'
                      ? 'Notifications are blocked in your browser settings.'
                      : notificationsEnabled
                        ? 'You will be notified about new messages while this tab is hidden.'
                        : 'Enable notifications to receive alerts for new messages while this tab is hidden.'}
                </p>
                <button
                  type="button"
                  disabled={
                    notificationPermission === 'unsupported' ||
                    notificationPermission === 'denied'
                  }
                  onClick={async () => {
                    if (notificationsEnabled) {
                      setNotificationsEnabled(false)
                      return
                    }
                    if (!('Notification' in window)) {
                      setNotificationPermission('unsupported')
                      return
                    }
                    try {
                      const permission =
                        await window.Notification.requestPermission()
                      setNotificationPermission(permission)
                      setNotificationsEnabled(permission === 'granted')
                    } catch {
                      setError('Unable to enable browser notifications.')
                    }
                  }}
                  className="mt-3 rounded-lg border border-gray-200 px-3 py-2 text-xs font-semibold text-gray-700 transition hover:bg-gray-100 disabled:cursor-not-allowed disabled:opacity-40"
                >
                  {notificationsEnabled
                    ? 'Disable notifications'
                    : 'Enable notifications'}
                </button>
              </div>
              <button
                type="button"
                onClick={onLogout}
                disabled={isSubmitting}
                className="mt-8 w-full rounded-xl border border-gray-200 px-4 py-3 text-sm font-semibold text-gray-600 hover:bg-gray-50 disabled:opacity-50"
              >
                Sign out
              </button>
            </div>
          ) : (
            <div className="p-3">
              <p className="px-3 py-2 text-[11px] font-bold uppercase tracking-[0.16em] text-gray-400">
                Recent conversations
              </p>
              {conversationLoading && (
                <p className="px-3 py-5 text-sm text-gray-400">
                  Loading your conversations...
                </p>
              )}
              {!conversationLoading && conversations.length === 0 && (
                <div className="px-3 py-8">
                  <p className="text-sm font-semibold text-gray-700">
                    No conversations yet
                  </p>
                  <p className="mt-2 text-xs leading-5 text-gray-400">
                    Search for someone by username and start your first
                    conversation.
                  </p>
                </div>
              )}
              {conversations.map((conversation) => {
                const selected =
                  conversation.conversation_id === selectedConversationId

                return (
                  <div
                    key={conversation.conversation_id}
                    className="flex items-center gap-1"
                  >
                    <button
                      type="button"
                      onClick={() => {
                        setMessages([])
                        setConversationCalls([])
                        setSelectedConversation(conversation)
                        setMarketplaceProductId(null)
                        setView('chats')
                      }}
                      className={`flex min-w-0 flex-1 items-center gap-3 rounded-xl p-3 text-left transition ${
                        selected
                          ? 'bg-green-50'
                          : 'hover:bg-gray-50'
                      }`}
                    >
                      <div className="relative flex h-11 w-11 shrink-0 items-center justify-center rounded-full bg-[#eaeae7] text-sm font-bold text-gray-700">
                        {initials(conversation.other_user.display_name)}
                        {conversation.other_user.is_online && (
                          <span
                            className="absolute bottom-0 right-0 h-3 w-3 rounded-full border-2 border-white bg-green-500"
                            title="Online"
                          />
                        )}
                      </div>
                      <div className="min-w-0 flex-1">
                        <p className="truncate text-sm font-semibold text-gray-900">
                          {conversation.other_user.display_name}
                        </p>
                        <p className="mt-1 truncate text-xs text-gray-400">
                          {conversation.other_user.username
                            ? `@${conversation.other_user.username}`
                            : 'NowV member'}
                        </p>
                        {(conversation.unread_count ?? 0) > 0 && (
                          <span className="mt-1 inline-flex min-w-5 items-center justify-center rounded-full bg-[#075E46] px-1.5 py-0.5 text-[10px] font-bold text-white">
                            {conversation.unread_count}
                          </span>
                        )}
                      </div>
                      {selected && (
                        <span className="h-2 w-2 rounded-full bg-[#075E46]" />
                      )}
                    </button>
                    <button
                      type="button"
                      onClick={() => void deleteConversationForMe(conversation)}
                      aria-label={`Delete chat with ${conversation.other_user.display_name}`}
                      title="Delete chat"
                      className="shrink-0 rounded-lg px-2 py-2 text-xs font-medium text-gray-400 transition hover:bg-red-50 hover:text-red-600 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-red-400"
                    >
                      Delete
                    </button>
                  </div>
                )
              })}
            </div>
          )}
        </div>

        <footer className="border-t border-gray-100 p-4">
          <div className="flex items-center gap-3">
            <button
              type="button"
              onClick={() => {
                setSelectedConversation(null)
                setMarketplaceProductId(null)
                setSearchQuery('')
                setView('profile')
              }}
              aria-label="Open profile settings"
              title="Edit profile"
              className="flex min-w-0 flex-1 items-center gap-3 rounded-xl p-1.5 text-left transition hover:bg-gray-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#075E46]"
            >
              <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-[#171717] text-xs font-bold text-white">
                {initials(currentUser.display_name)}
              </span>
              <span className="min-w-0 flex-1">
                <span className="block truncate text-xs font-semibold">
                  {currentUser.display_name}
                </span>
                <span className="block truncate text-[11px] text-gray-400">
                  {currentUser.username
                    ? `@${currentUser.username}`
                    : 'NowV member'}
                </span>
                <span className="mt-0.5 block text-[10px] font-semibold text-[#075E46] lg:hidden">
                  Edit profile
                </span>
              </span>
            </button>
            <button
              type="button"
              onClick={onLogout}
              disabled={isSubmitting}
              className="text-xs font-semibold text-gray-400 hover:text-[#075E46] disabled:opacity-50 lg:hidden"
            >
              Sign out
            </button>
          </div>
        </footer>
      </section>

      {/* Active conversation */}
      <section
        className={`min-w-0 flex-1 flex-col ${
          view === 'profile'
            ? 'hidden'
            : selectedConversation || view === 'marketplace' || view === 'shop'
              ? 'flex'
              : 'hidden lg:flex'
        }`}
      >
        {workspaceMessage && (
          <div
            role="alert"
            className="border-b border-green-200 bg-green-50 px-5 py-3 text-sm text-green-800"
          >
            {workspaceMessage}
          </div>
        )}

        {error && (
          <div
            role="alert"
            className="flex items-center justify-between gap-3 border-b border-red-100 bg-red-50 px-5 py-3 text-sm text-red-700"
          >
            <span>{error}</span>
            <button
              type="button"
              onClick={() => setError('')}
              aria-label="Dismiss error"
              className="font-semibold"
            >
              ✕
            </button>
          </div>
        )}

        {view === 'marketplace' ? (
          <Suspense fallback={<div className="flex flex-1 items-center justify-center text-sm text-gray-500">Loading Marketplace...</div>}>
            <Marketplace
              creatingConversation={creatingConversation}
              initialProductId={marketplaceProductId}
              onProductSelectionChange={setMarketplaceProductId}
              onBackToChats={() => {
                setSelectedConversation(null)
                setSearchQuery('')
                setMarketplaceProductId(null)
                setView('chats')
              }}
              onMessageSeller={(seller: MarketplaceSeller, productId: string) => {
                void messageSellerWithProduct(seller, productId)
              }}
            />
          </Suspense>
        ) : view === 'shop' ? (
          <Suspense fallback={<div className="flex flex-1 items-center justify-center text-sm text-gray-500">Loading Seller Verification...</div>}>
            <SellerVerification />
          </Suspense>
        ) : view === 'profile' ? (
          <div className="flex flex-1 items-center justify-center p-8 text-center">
            <div className="max-w-sm">
              <NowVSymbol />
              <h2 className="mt-5 text-2xl font-bold">Your NowV profile</h2>
              <p className="mt-2 text-sm leading-6 text-gray-500">
                Your account is ready. Your conversations and contacts are
                protected by your signed-in session.
              </p>
            </div>
          </div>
        ) : selectedConversation ? (
          <>
            <header className="flex h-[76px] shrink-0 items-center gap-3 border-b border-gray-200 bg-white px-4 sm:px-7">
              <button
                type="button"
                onClick={() => setSelectedConversation(null)}
                aria-label="Back to conversations"
                className="mr-1 rounded-lg px-2 py-2 text-lg text-gray-500 hover:bg-gray-100 lg:hidden"
              >
                ‹
              </button>
              <div className="relative flex h-10 w-10 shrink-0 items-center justify-center rounded-full bg-[#171717] text-sm font-bold text-white">
                {initials(selectedConversation.other_user.display_name)}
                {selectedConversation.other_user.is_online && (
                  <span
                    className="absolute bottom-0 right-0 h-3 w-3 rounded-full border-2 border-white bg-green-500"
                    title="Online"
                  />
                )}
              </div>
              <div className="min-w-0 flex-1">
                <h2 className="truncate text-sm font-bold text-gray-900">
                  {selectedConversation.other_user.display_name}
                </h2>
                <p className="mt-0.5 truncate text-xs text-gray-400">
                  {selectedConversation.other_user.username
                    ? `@${selectedConversation.other_user.username}`
                    : selectedConversation.other_user.nowv_id}
                  {' · '}
                  {peerTyping?.conversationId === selectedConversationId &&
                  peerTyping.isTyping ? (
                    <span
                      role="status"
                      className="inline-flex items-center gap-1 font-semibold text-[#075E46]"
                    >
                      Typing
                      <span className="inline-flex items-center gap-0.5">
                        <span className="animate-bounce">.</span>
                        <span className="animate-bounce [animation-delay:120ms]">.</span>
                        <span className="animate-bounce [animation-delay:240ms]">.</span>
                      </span>
                    </span>
                  ) : (
                    selectedConversation.other_user.is_online ? 'Online' : 'Offline'
                  )}
                </p>
              </div>
              <button
                type="button"
                disabled={callActionBusy || Boolean(outgoingCall) || Boolean(activeCall)}
                onClick={() => void startCall('voice')}
                title="Start voice call"
                aria-label="Start voice call"
                className="flex h-10 w-10 items-center justify-center rounded-full border border-gray-300 bg-transparent text-gray-900 shadow-none transition hover:border-[#075E46] hover:bg-[#075E46] hover:text-white focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#075E46] focus-visible:ring-offset-2 disabled:cursor-not-allowed disabled:border-gray-200 disabled:bg-transparent disabled:text-gray-300 disabled:shadow-none"
              >
                <svg
                  aria-hidden="true"
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="1.8"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                  className="h-5 w-5"
                >
                  <path d="M7.2 3.8h2.5l1.2 4.1-1.8 1.8a14.2 14.2 0 0 0 5.2 5.2l1.8-1.8 4.1 1.2v2.5c0 .9-.7 1.6-1.6 1.6A15.8 15.8 0 0 1 5.6 5.4c0-.9.7-1.6 1.6-1.6Z" />
                </svg>
              </button>
              <button
                type="button"
                disabled={callActionBusy || Boolean(outgoingCall) || Boolean(activeCall)}
                onClick={() => void startCall('video')}
                title="Start video call"
                aria-label="Start video call"
                className="flex h-10 w-10 items-center justify-center rounded-full border border-gray-300 bg-transparent text-gray-900 shadow-none transition hover:border-[#075E46] hover:bg-[#075E46] hover:text-white focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#075E46] focus-visible:ring-offset-2 disabled:cursor-not-allowed disabled:border-gray-200 disabled:bg-transparent disabled:text-gray-300 disabled:shadow-none"
              >
                <svg
                  aria-hidden="true"
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="1.8"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                  className="h-5 w-5"
                >
                  <rect x="3" y="6" width="13" height="12" rx="2" />
                  <path d="m16 10 5-3v10l-5-3" />
                </svg>
              </button>
              <button
                type="button"
                onClick={() => {
                  setMessagesLoading(true)
                  void apiRequest<{ messages: ChatMessage[] }>(
                    `/api/v1/messaging/conversations/${selectedConversation.conversation_id}/messages`
                  )
                    .then((data) => {
                      const serverMessageIds = new Set(
                        data.messages.map((message) => message.message_id),
                      )
                      const pendingVoiceMessages = Array.from(
                        pendingVoiceUploadsRef.current.values(),
                      )
                        .filter(
                          (pending) =>
                            pending.conversationId === selectedConversation.conversation_id,
                        )
                        .map((pending) => pending.message)
                        .filter((message) => !serverMessageIds.has(message.message_id))
                      const pendingTextMessages = pendingTextMessagesFor(
                        selectedConversation.conversation_id,
                        selectedConversation.other_user.nowv_id,
                        data.messages,
                      )
                      const pendingProductMessages = Array.from(
                        pendingProductShareMessagesRef.current.values(),
                      ).filter(
                        (message) =>
                          message.conversation_id === selectedConversation.conversation_id &&
                          !serverMessageIds.has(message.message_id),
                      )
                      setMessages([
                        ...data.messages,
                        ...pendingVoiceMessages,
                        ...pendingTextMessages,
                        ...pendingProductMessages,
                      ])
                    })
                    .catch((err: unknown) =>
                      setError(
                        err instanceof Error
                          ? err.message
                          : 'Unable to refresh messages.'
                      )
                    )
                    .finally(() => setMessagesLoading(false))
                }}
                disabled={messagesLoading}
                title="Refresh messages"
                aria-label="Refresh messages"
                className="rounded-lg px-3 py-2 text-sm text-gray-500 transition hover:bg-gray-100 disabled:opacity-40"
              >
                ↻
              </button>
            </header>

            <div
              ref={messagesContainerRef}
              className="flex min-h-0 flex-1 flex-col overflow-y-auto px-4 py-6 sm:px-8"
              onScroll={(event) => {
                const element = event.currentTarget
                const distanceFromBottom =
                  element.scrollHeight - element.scrollTop - element.clientHeight
                shouldAutoScrollRef.current = distanceFromBottom < 120
              }}
            >
              <div className="mx-auto mb-7 max-w-md text-center">
                <span className="rounded-full bg-white px-4 py-2 text-[11px] text-gray-400 shadow-sm">
                  Private conversation · Messages are visible to participants
                </span>
              </div>

              {messagesLoading && messages.length === 0 && (
                <p className="py-8 text-center text-sm text-gray-400">
                  Loading messages...
                </p>
              )}

              {!messagesLoading && messages.length === 0 && conversationCalls.length === 0 && (
                <div className="flex flex-1 flex-col items-center justify-center py-10 text-center">
                  <div className="flex h-16 w-16 items-center justify-center rounded-full bg-white text-2xl text-[#075E46] shadow-sm">
                    ✦
                  </div>
                  <h3 className="mt-5 text-lg font-bold text-gray-800">
                    Start the conversation
                  </h3>
                  <p className="mt-2 max-w-xs text-sm leading-6 text-gray-400">
                    Say hello to {selectedConversation.other_user.display_name}.
                    Your messages will appear here.
                  </p>
                </div>
              )}

              <div className="mx-auto flex w-full max-w-3xl flex-col gap-3">
                {buildTimelineItems(
                  messages,
                  conversationCalls,
                  selectedConversationId ?? '',
                ).map((item) => {
                  if (item.kind === 'call') {
                    const call = item.call
                    const isMine =
                      call.caller_id !== selectedConversation.other_user.nowv_id
                    const isMissed = call.status === 'missed'
                    const callTitle =
                      call.call_type === 'video' ? 'Video call' : 'Voice call'
                    const callDetail =
                      isMissed
                        ? 'No answer'
                        : call.status === 'rejected'
                          ? 'Declined'
                          : call.status === 'cancelled'
                            ? 'Cancelled'
                            : 'Ended'

                    return (
                      <div
                        key={`call-${call.call_id}`}
                        className={`flex ${isMine ? 'justify-end' : 'justify-start'}`}
                      >
                        <div
                          className={`flex max-w-[85%] items-center gap-3 rounded-2xl px-4 py-3 shadow-sm sm:max-w-[72%] ${
                            isMine
                              ? 'rounded-br-md bg-[#075E46] text-white'
                              : 'rounded-bl-md border border-gray-100 bg-white text-gray-800'
                          }`}
                        >
                          <span
                            aria-hidden="true"
                            className={`flex h-10 w-10 shrink-0 items-center justify-center rounded-full ${
                              isMine ? 'bg-black/20' : 'bg-green-50'
                            } ${
                              isMissed
                                ? 'text-red-600'
                                : isMine
                                  ? 'text-white'
                                  : 'text-[#075E46]'
                            }`}
                          >
                            <svg
                              viewBox="0 0 24 24"
                              fill="none"
                              stroke="currentColor"
                              strokeWidth="1.8"
                              strokeLinecap="round"
                              strokeLinejoin="round"
                              className="h-5 w-5"
                            >
                              {call.call_type === 'video' ? (
                                <>
                                  <rect x="3" y="6" width="13" height="12" rx="2" />
                                  <path d="m16 10 5-3v10l-5-3" />
                                </>
                              ) : (
                                <path d="M7.2 3.8h2.5l1.2 4.1-1.8 1.8a14.2 14.2 0 0 0 5.2 5.2l1.8-1.8 4.1 1.2v2.5c0 .9-.7 1.6-1.6 1.6A15.8 15.8 0 0 1 5.6 5.4c0-.9.7-1.6 1.6-1.6Z" />
                              )}
                            </svg>
                          </span>
                          <div className="min-w-0">
                            <p className="text-sm font-semibold">{callTitle}</p>
                            <p
                              className={`text-sm ${
                                isMine ? 'text-white/70' : isMissed ? 'text-red-600' : 'text-gray-500'
                              }`}
                            >
                              {callDetail}
                            </p>
                            {call.created_at && (
                              <p
                                className={`mt-1 text-right text-[10px] ${
                                  isMine ? 'text-white/55' : 'text-gray-400'
                                }`}
                              >
                                {formatTime(call.created_at)}
                              </p>
                            )}
                          </div>
                        </div>
                      </div>
                    )
                  }

                  const message = item.message
                  const isMine =
                    message.sender_id !==
                    selectedConversation.other_user.nowv_id

                  return (
                    <div
                      key={message.message_id}
                      className={`flex ${isMine ? 'justify-end' : 'justify-start'}`}
                    >
                      <div
                        onContextMenu={
                          message.message_type === 'marketplace_offer'
                            ? undefined
                            : (event) => {
                                event.preventDefault()
                                openMessageMenu(message.message_id)
                              }
                        }
                        onTouchStart={
                          message.message_type === 'marketplace_offer'
                            ? undefined
                            : () => {
                                clearMessageLongPress()
                                messageLongPressTimerRef.current = setTimeout(
                                  () => openMessageMenu(message.message_id),
                                  550,
                                )
                              }
                        }
                        onTouchEnd={
                          message.message_type === 'marketplace_offer'
                            ? undefined
                            : clearMessageLongPress
                        }
                        onTouchMove={
                          message.message_type === 'marketplace_offer'
                            ? undefined
                            : clearMessageLongPress
                        }
                        onTouchCancel={
                          message.message_type === 'marketplace_offer'
                            ? undefined
                            : clearMessageLongPress
                        }
                        className={`relative max-w-[85%] rounded-2xl px-4 py-3 shadow-sm sm:max-w-[72%] ${
                          isMine
                            ? 'rounded-br-md bg-[#075E46] text-white'
                            : 'rounded-bl-md border border-gray-100 bg-white text-gray-800'
                        }`}
                      >
                        {message.deleted_at ? (
                          <p className="text-sm italic opacity-70">
                            This message was deleted
                          </p>
                        ) : message.message_type === 'marketplace_offer' ? (
                          <MarketplaceOfferCard
                            offerId={message.marketplace_offer_id ?? ''}
                            peerUserId={selectedConversation.other_user.nowv_id}
                            onNewOfferMessage={appendMarketplaceOfferMessage}
                          />
                        ) : message.message_type === 'product' ? (
                          <div className="min-w-[220px] max-w-sm overflow-hidden rounded-xl border border-gray-200 bg-white text-gray-800">
                            {message.shared_product_snapshot?.images?.[0] && (
                              <img
                                src={message.shared_product_snapshot.images[0].url}
                                alt={
                                  message.shared_product_snapshot.images[0].alt_text ||
                                  message.shared_product_snapshot.name
                                }
                                loading="lazy"
                                className="h-40 w-full object-cover"
                              />
                            )}
                            <div className="p-3">
                              <p className="text-[10px] font-semibold uppercase tracking-wide text-[#D85F12]">
                                Shared product
                              </p>
                              <p className="mt-1 break-words text-sm font-bold">
                                {message.shared_product_snapshot?.name || 'Product unavailable'}
                              </p>
                              {message.shared_product_snapshot && (
                                <>
                                  <p className="mt-1 text-base font-semibold">
                                    {(() => {
                                      const snapshot = message.shared_product_snapshot!
                                      const amount = Number(snapshot.price)
                                      try {
                                        return new Intl.NumberFormat(undefined, {
                                          style: 'currency',
                                          currency: snapshot.currency,
                                          maximumFractionDigits: 2,
                                        }).format(amount)
                                      } catch {
                                        return `${snapshot.price} ${snapshot.currency}`
                                      }
                                    })()}
                                  </p>
                                  <p className="mt-1 text-xs text-gray-500">
                                    {message.shared_product_snapshot.seller.shop_name}
                                    {' · '}
                                    {[message.shared_product_snapshot.seller.city,
                                      message.shared_product_snapshot.seller.country]
                                      .filter(Boolean)
                                      .join(', ')}
                                  </p>
                                  {message.shared_product_snapshot.description && (
                                    <p className="mt-2 line-clamp-3 whitespace-pre-wrap break-words text-xs leading-5 text-gray-600">
                                      {message.shared_product_snapshot.description}
                                    </p>
                                  )}
                                </>
                              )}
                            </div>
                          </div>
                        ) : message.message_type === 'attachment' ? (
                          <div className="min-w-[220px]">
                            <p className="mb-2 text-xs font-semibold">
                              {message.attachment_kind === 'photo'
                                ? 'Photo'
                                : message.attachment_kind === 'video'
                                  ? 'Video'
                                  : 'Document'}
                              {message.attachment_size_bytes
                                ? ` · ${formatFileSize(message.attachment_size_bytes)}`
                                : ''}
                            </p>

                            {message.attachment_kind === 'photo' &&
                              attachmentPreviewUrls[message.message_id] && (
                                <img
                                  src={attachmentPreviewUrls[message.message_id]}
                                  alt={message.attachment_caption || message.attachment_filename || 'Shared photo'}
                                  loading="lazy"
                                  className="mb-3 max-h-72 max-w-full rounded-xl object-contain"
                                />
                              )}

                            {message.attachment_kind === 'video' &&
                              attachmentPreviewUrls[message.message_id] && (
                                <video
                                  controls
                                  preload="metadata"
                                  src={attachmentPreviewUrls[message.message_id]}
                                  className="mb-3 max-h-72 max-w-full rounded-xl"
                                />
                              )}

                            <a
                              href={`/api/v1/messaging/conversations/${message.conversation_id}/messages/${message.message_id}/attachment`}
                              download={message.attachment_filename || undefined}
                              className={`block break-all text-sm font-semibold underline underline-offset-2 ${
                                isMine ? 'text-white' : 'text-[#D85F12]'
                              }`}
                            >
                              {message.attachment_filename || 'Download attachment'}
                            </a>

                            {message.attachment_caption && (
                              <p className="mt-2 whitespace-pre-wrap break-words text-sm leading-5">
                                {message.attachment_caption}
                              </p>
                            )}

                            {message.transcription && (
                              <div className={`mt-2 border-t pt-2 ${
                                isMine ? 'border-white/15' : 'border-gray-100'
                              }`}>
                                <p className={`text-[10px] font-semibold uppercase tracking-wide ${
                                  isMine ? 'text-white/50' : 'text-gray-400'
                                }`}>
                                  Original speech · {message.transcription_language || message.source_language || 'Transcription'}
                                </p>
                                <p className="mt-1 whitespace-pre-wrap break-words text-sm leading-5">
                                  {message.transcription}
                                </p>
                              </div>
                            )}

                            {message.translated_text && (
                              <div className={`mt-2 border-t pt-2 ${
                                isMine ? 'border-white/15' : 'border-gray-100'
                              }`}>
                                <p className={`text-[10px] font-semibold uppercase tracking-wide ${
                                  isMine ? 'text-white/50' : 'text-gray-400'
                                }`}>
                                  Translation · {message.target_language || 'Recipient language'}
                                </p>
                                <div className="mt-1 flex items-start gap-2">
                                  <p className="min-w-0 flex-1 whitespace-pre-wrap break-words text-sm leading-5">
                                    {message.translated_text}
                                  </p>
                                  <button
                                    type="button"
                                    onClick={() => speakTranslation(message)}
                                    aria-label="Read translation aloud"
                                    title="Read translation aloud"
                                    className="shrink-0 rounded-md px-1 py-0.5 text-sm transition hover:bg-white/10"
                                  >
                                    <span aria-hidden="true">🔊</span>
                                  </button>
                                </div>
                              </div>
                            )}
                          </div>
                        ) : message.message_type === 'voice' ? (
                          <div className="min-w-[220px]">
                            <p className="mb-2 text-xs font-semibold">
                              Voice message · {formatDuration(message.audio_duration_ms)}
                            </p>
                            <audio
                              controls
                              preload="none"
                              src={
                                message.local_audio_url ||
                                `/api/v1/messaging/conversations/${message.conversation_id}/messages/${message.message_id}/audio`
                              }
                              className="mb-3 h-10 w-full"
                            />
                            {message.upload_status === 'uploading' && (
                              <div className="mb-2 flex items-center gap-3 text-xs">
                                <p role="status" className="opacity-70">
                                  Uploading…
                                </p>
                                <button
                                  type="button"
                                  onClick={() => cancelVoiceUpload(message.message_id)}
                                  className={`font-semibold underline underline-offset-2 ${
                                    isMine ? 'text-white' : 'text-[#D85F12]'
                                  }`}
                                >
                                  Cancel
                                </button>
                              </div>
                            )}
                            {(message.upload_status === 'failed' ||
                              message.upload_status === 'cancelled') && (
                              <div className="mb-2 flex items-center gap-3 text-xs">
                                <span className="text-red-400">
                                  {message.upload_status === 'cancelled'
                                    ? 'Upload cancelled'
                                    : 'Upload failed'}
                                </span>
                                <button
                                  type="button"
                                  onClick={() => void uploadVoiceMessage(message.message_id)}
                                  disabled={voiceSending}
                                  className={`font-semibold underline underline-offset-2 disabled:opacity-40 ${
                                    isMine ? 'text-white' : 'text-[#D85F12]'
                                  }`}
                                >
                                  Retry
                                </button>
                              </div>
                            )}
                            {message.transcription && (
                              <div className={`border-t pt-2 ${
                                isMine ? 'border-white/15' : 'border-gray-100'
                              }`}>
                                <p className={`text-[10px] font-semibold uppercase tracking-wide ${
                                  isMine ? 'text-white/50' : 'text-gray-400'
                                }`}>
                                  Original · {message.transcription_language || message.source_language || 'Transcription'}
                                </p>
                                <p className="mt-1 whitespace-pre-wrap break-words text-sm leading-5">
                                  {message.transcription}
                                </p>
                              </div>
                            )}
                            {message.translated_text && (
                              <div className={`mt-2 border-t pt-2 ${
                                isMine ? 'border-white/15' : 'border-gray-100'
                              }`}>
                                <p className={`text-[10px] font-semibold uppercase tracking-wide ${
                                  isMine ? 'text-white/50' : 'text-gray-400'
                                }`}>
                                  Translation · {message.target_language || 'Recipient language'}
                                </p>
                                <div className="mt-1 flex items-start gap-2">
                                  <p className="min-w-0 flex-1 whitespace-pre-wrap break-words text-sm leading-5">
                                    {message.translated_text}
                                  </p>
                                  <button
                                    type="button"
                                    onClick={() => speakTranslation(message)}
                                    aria-label="Read translation aloud"
                                    title="Read translation aloud"
                                    className="shrink-0 rounded-md px-1 py-0.5 text-sm transition hover:bg-white/10"
                                  >
                                    <span aria-hidden="true">🔊</span>
                                  </button>
                                </div>
                                {message.translated_audio_available && (
                                  <div className="mt-2">
                                    <p className={`mb-1 text-[10px] font-semibold ${
                                      isMine ? 'text-white/50' : 'text-gray-400'
                                    }`}>
                                      Listen to translation
                                    </p>
                                    <audio
                                      controls
                                      preload="none"
                                      src={`/api/v1/messaging/conversations/${message.conversation_id}/messages/${message.message_id}/translated-audio`}
                                      className="h-10 w-full"
                                    />
                                  </div>
                                )}
                              </div>
                            )}
                          </div>
                        ) : (
                          <>
                            <p className="whitespace-pre-wrap break-words text-sm leading-6">
                              {message.body}
                            </p>
                            {message.translated_text && (
                              <div className={`mt-2 border-t pt-2 ${
                                isMine ? 'border-white/15' : 'border-gray-100'
                              }`}>
                                <p className={`text-[10px] font-semibold uppercase tracking-wide ${
                                  isMine ? 'text-white/50' : 'text-gray-400'
                                }`}>
                                  Translation · {message.target_language || 'Recipient language'}
                                </p>
                                <div className="mt-1 flex items-start gap-2">
                                  <p className="min-w-0 flex-1 whitespace-pre-wrap break-words text-sm leading-5">
                                    {message.translated_text}
                                  </p>
                                  <button
                                    type="button"
                                    onClick={() => speakTranslation(message)}
                                    aria-label="Read translation aloud"
                                    title="Read translation aloud"
                                    className="shrink-0 rounded-md px-1 py-0.5 text-sm transition hover:bg-white/10"
                                  >
                                    <span aria-hidden="true">🔊</span>
                                  </button>
                                </div>
                              </div>
                            )}
                          </>
                        )}
                        {message.reply_preview && (
                          <div className={`mb-2 rounded-lg border-l-2 px-2 py-1 text-xs ${
                            isMine
                              ? 'border-white/40 bg-white/10 text-white/75'
                              : 'border-[#075E46] bg-gray-50 text-gray-600'
                          }`}>
                            <p className="font-semibold">Reply</p>
                            <p className="truncate">
                              {message.reply_preview.available
                                ? message.reply_preview.body || 'Shared message'
                                : 'Original message unavailable'}
                            </p>
                          </div>
                        )}
                        {contextMenuMessageId === message.message_id &&
                          message.message_type !== 'marketplace_offer' && (
                          <div
                            role="menu"
                            aria-label="Message actions"
                            className="absolute bottom-full right-0 z-30 mb-2 flex w-52 flex-col overflow-hidden rounded-xl border border-gray-200 bg-white p-1 text-left text-xs text-gray-800 shadow-xl"
                          >
                            <button type="button" role="menuitem" onClick={() => beginReply(message)} className="rounded-lg px-3 py-2 text-left hover:bg-gray-100">Reply</button>
                            {isMine && message.message_type === 'text' && !message.deleted_at && (
                              <button type="button" role="menuitem" onClick={() => beginEdit(message)} className="rounded-lg px-3 py-2 text-left hover:bg-gray-100">Edit message</button>
                            )}
                            {message.message_type === 'text' && !message.deleted_at && (
                              <button type="button" role="menuitem" onClick={() => { setForwardingMessage(message); setForwardSuccess(''); setContextMenuMessageId(null); }} className="rounded-lg px-3 py-2 text-left hover:bg-gray-100">Forward</button>
                            )}
                            <button type="button" role="menuitem" onClick={() => void copyMessage(message)} className="rounded-lg px-3 py-2 text-left hover:bg-gray-100">Copy</button>
                            {!message.deleted_at && (
                              <div className="flex items-center justify-around border-t border-gray-100 px-1 py-2">
                                {['👍', '❤️', '😂', '😮', '😢', '🙏'].map((emoji) => (
                                  <button key={emoji} type="button" title={`React ${emoji}`} onClick={() => void changeMessageReaction(message, emoji)} className="rounded-md p-1 text-base hover:bg-gray-100">{emoji}</button>
                                ))}
                              </div>
                            )}
                            {!message.deleted_at && (
                              <div className="border-t border-gray-100 pt-1">
                                <button type="button" role="menuitem" onClick={() => void changeMessageReaction(message, '👍', true)} className="w-full rounded-lg px-3 py-2 text-left hover:bg-gray-100">Remove 👍</button>
                              </div>
                            )}
                            <div className="flex flex-col border-t border-gray-100 pt-1">
                              <button
                                type="button"
                                role="menuitem"
                                onClick={() => void deleteMessageForMe(message)}
                                className="rounded-lg px-3 py-2 text-left text-red-600 hover:bg-red-50"
                              >
                                Delete for me
                              </button>
                              {isMine && !message.deleted_at && (
                                <button
                                  type="button"
                                  role="menuitem"
                                  onClick={() => void deleteMessage(message)}
                                  className="rounded-lg px-3 py-2 text-left text-red-600 hover:bg-red-50"
                                >
                                  Delete for everyone
                                </button>
                              )}
                            </div>
                            <button type="button" onClick={() => setContextMenuMessageId(null)} className="rounded-lg px-3 py-2 text-left text-gray-400 hover:bg-gray-100">Close</button>
                          </div>
                        )}
                        {message.send_status && (
                          <div className="mt-2 flex items-center justify-end gap-2 text-[11px]">
                            {message.send_status === 'sending' ? (
                              <span
                                role="status"
                                className={isMine ? 'text-white/65' : 'text-gray-500'}
                              >
                                Sending…
                              </span>
                            ) : (
                              <>
                                <span className="text-red-400">Not sent</span>
                                <button
                                  type="button"
                                  onClick={() => void sendPendingTextMessage(message.message_id)}
                                  disabled={sending}
                                  className={`font-semibold underline underline-offset-2 disabled:opacity-40 ${
                                    isMine ? 'text-white' : 'text-[#D85F12]'
                                  }`}
                                >
                                  Retry
                                </button>
                              </>
                            )}
                          </div>
                        )}
                        <p
                          className={`mt-1.5 text-right text-[10px] ${
                            isMine ? 'text-white/45' : 'text-gray-400'
                          }`}
                        >
                          {formatTime(message.created_at)}
                          {message.edited_at && !message.deleted_at ? ' · Edited' : ''}
                          {isMine ? ' · You' : ''}
                        </p>
                      </div>
                    </div>
                  )
                })}

              </div>
            </div>

            <div className="shrink-0 border-t border-gray-200 bg-white px-4 py-4 sm:px-8">
              {(replyingTo || editingMessageId) && (
                <div className="mx-auto mb-3 flex max-w-3xl items-center gap-3 rounded-xl border border-gray-200 bg-gray-50 px-3 py-2">
                  <div className="min-w-0 flex-1">
                    <p className="text-xs font-semibold text-[#D85F12]">
                      {editingMessageId ? 'Editing message' : 'Replying to message'}
                    </p>
                    <p className="truncate text-xs text-gray-500">
                      {editingMessageId
                        ? 'Update your message below'
                        : replyingTo?.body || replyingTo?.attachment_filename || 'Shared message'}
                    </p>
                  </div>
                  <button type="button" onClick={() => { setReplyingTo(null); setEditingMessageId(null); setDraft(''); }} className="rounded-lg px-2 py-1 text-xs text-gray-500 hover:bg-gray-200">Cancel</button>
                </div>
              )}
              {forwardingMessage && (
                <div className="mx-auto mb-3 max-w-3xl rounded-xl border border-gray-200 bg-gray-50 p-3">
                  <div className="mb-2 flex items-center justify-between">
                    <p className="text-xs font-semibold text-gray-700">Forward to…</p>
                    <button type="button" onClick={() => setForwardingMessage(null)} className="text-xs text-gray-500">Cancel</button>
                  </div>
                  <div className="flex flex-wrap gap-2">
                    {conversations
                      .filter((conversation) => conversation.conversation_id !== selectedConversation?.conversation_id)
                      .map((conversation) => (
                        <button
                          key={conversation.conversation_id}
                          type="button"
                          onClick={() => void forwardMessageTo(forwardingMessage, conversation)}
                          className="rounded-lg border border-gray-200 bg-white px-3 py-2 text-xs font-medium text-gray-700 hover:border-[#075E46]"
                        >
                          {conversation.other_user.display_name}
                        </button>
                      ))}
                    {conversations.length <= 1 && (
                      <p className="text-xs text-gray-500">Start another conversation before forwarding.</p>
                    )}
                  </div>
                </div>
              )}
              {forwardSuccess && (
                <p role="status" className="mx-auto mb-3 max-w-3xl text-xs text-green-700">
                  {forwardSuccess}
                </p>
              )}
              {selectedAttachment && (
                <div className="mx-auto mb-3 flex max-w-3xl flex-wrap items-center gap-2 rounded-xl border border-gray-200 bg-[#f7f7f5] p-3">
                  <div className="min-w-0 flex-1">
                    <p className="truncate text-xs font-semibold text-gray-700">
                      {selectedAttachment.name}
                    </p>
                    <p className="text-[10px] text-gray-400">
                      {formatFileSize(selectedAttachment.size)}
                    </p>
                  </div>
                  <input
                    value={attachmentCaption}
                    onChange={(event) => setAttachmentCaption(event.target.value)}
                    maxLength={2000}
                    placeholder="Add a caption (optional)"
                    aria-label="Attachment caption"
                    className="min-w-[140px] flex-1 rounded-lg border border-gray-200 bg-white px-3 py-2 text-xs outline-none focus:border-[#075E46]"
                  />

                  <button
                    type="button"
                    onClick={() => void sendAttachment()}
                    disabled={attachmentSending || sending || isRecording || voiceSending}
                    className="rounded-lg bg-[#075E46] px-4 py-2 text-xs font-semibold text-white disabled:opacity-40"
                  >
                    {attachmentSending
                      ? 'Uploading...'
                      : attachmentUploadFailed
                        ? 'Retry upload'
                        : 'Send file'}
                  </button>
                  <button
                    type="button"
                    onClick={cancelAttachmentUpload}
                    aria-label="Cancel attachment"
                    className="rounded-lg px-2 py-2 text-xs text-gray-500 hover:bg-gray-100"
                  >
                    Cancel
                  </button>
                </div>
              )}
              {offerComposerVisible && (
                <div className="mx-auto mb-3 w-full max-w-3xl rounded-xl border border-[#075E46]/20 bg-white p-4 shadow-sm">
                  <div className="mb-3 flex items-center justify-between gap-3">
                    <div>
                      <p className="text-sm font-semibold text-gray-900">
                        Make a structured offer
                      </p>
                      <p className="mt-1 text-[11px] text-gray-500">
                        Offer terms are recorded separately from ordinary chat messages.
                      </p>
                    </div>
                    <button
                      type="button"
                      onClick={() => setOfferComposerOpen(false)}
                      className="rounded-lg px-2 py-1 text-xs text-gray-500 hover:bg-gray-100"
                    >
                      Close
                    </button>
                  </div>

                  {offerProductsLoading ? (
                    <p role="status" className="py-3 text-xs text-gray-500">
                      Loading active products…
                    </p>
                  ) : offerProducts.length === 0 ? (
                    <p className="rounded-lg bg-gray-50 p-3 text-xs leading-5 text-gray-600">
                      Neither participant has an active marketplace product available for an offer in this conversation.
                    </p>
                  ) : (
                    <form
                      onSubmit={(event) => void submitMarketplaceOffer(event)}
                      className="space-y-3"
                    >
                      <label className="block text-xs font-medium text-gray-600">
                        Product
                        <select
                          required
                          value={offerProductId}
                          onChange={(event) => {
                            const nextProduct = offerProducts.find(
                              (product) => product.product_id === event.target.value,
                            )
                            setOfferProductId(event.target.value)
                            if (nextProduct) {
                              setOfferUnitPrice(String(nextProduct.price))
                              setOfferCurrency(nextProduct.currency.toUpperCase())
                            }
                          }}
                          className="mt-1 w-full rounded-lg border border-gray-200 bg-white px-3 py-2 text-sm text-gray-900 outline-none focus:border-[#075E46]"
                        >
                          {offerProducts.map((product) => (
                            <option key={product.product_id} value={product.product_id}>
                              {product.name} · {product.offer_owner_label} · {product.price} {product.currency}
                            </option>
                          ))}
                        </select>
                      </label>

                      {selectedOfferProduct && (
                        <div className="flex items-center gap-3 rounded-lg bg-gray-50 p-2">
                          {selectedOfferProduct.images?.[0]?.url && (
                            <img
                              src={selectedOfferProduct.images[0].url}
                              alt={
                                selectedOfferProduct.images[0].alt_text ||
                                selectedOfferProduct.name
                              }
                              className="h-12 w-12 rounded-lg object-cover"
                            />
                          )}
                          <div className="min-w-0">
                            <p className="truncate text-xs font-semibold text-gray-800">
                              {selectedOfferProduct.name}
                            </p>
                            <p className="mt-1 text-[10px] text-gray-500">
                              Listed price: {selectedOfferProduct.price}{' '}
                              {selectedOfferProduct.currency}
                              {' · '}
                              {selectedOfferProduct.availability_status.replaceAll('_', ' ')}
                            </p>
                          </div>
                        </div>
                      )}

                      <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                        <label className="text-xs font-medium text-gray-600">
                          Quantity
                          <input
                            type="number"
                            min="1"
                            max="10000"
                            step="1"
                            required
                            value={offerQuantity}
                            onChange={(event) => setOfferQuantity(event.target.value)}
                            className="mt-1 w-full rounded-lg border border-gray-200 px-3 py-2 text-sm text-gray-900"
                          />
                        </label>
                        <label className="text-xs font-medium text-gray-600 sm:col-span-1">
                          Unit price
                          <input
                            type="number"
                            min="0.000001"
                            step="0.000001"
                            required
                            value={offerUnitPrice}
                            onChange={(event) => setOfferUnitPrice(event.target.value)}
                            className="mt-1 w-full rounded-lg border border-gray-200 px-3 py-2 text-sm text-gray-900"
                          />
                        </label>
                        <label className="text-xs font-medium text-gray-600">
                          Currency
                          <input
                            type="text"
                            required
                            minLength={3}
                            maxLength={3}
                            pattern="[A-Z]{3}"
                            value={offerCurrency}
                            onChange={(event) =>
                              setOfferCurrency(event.target.value.toUpperCase())
                            }
                            className="mt-1 w-full rounded-lg border border-gray-200 px-3 py-2 text-sm uppercase text-gray-900"
                          />
                        </label>
                      </div>

                      <label className="block text-xs font-medium text-gray-600">
                        Note (optional)
                        <textarea
                          rows={2}
                          maxLength={500}
                          value={offerNote}
                          onChange={(event) => setOfferNote(event.target.value)}
                          placeholder="Add details about this offer"
                          className="mt-1 w-full resize-y rounded-lg border border-gray-200 px-3 py-2 text-sm text-gray-900 outline-none focus:border-[#075E46]"
                        />
                      </label>

                      <div className="flex flex-wrap items-center justify-between gap-3">
                        <p className="text-[10px] text-gray-400">
                          Offers remain valid for 48 hours. Shipping and payment are handled separately.
                        </p>
                        <button
                          type="submit"
                          disabled={
                            offerSubmitting ||
                            !offerProductId ||
                            !Number.isInteger(Number(offerQuantity)) ||
                            Number(offerQuantity) < 1 ||
                            Number(offerQuantity) > 10000 ||
                            !Number.isFinite(Number(offerUnitPrice)) ||
                            Number(offerUnitPrice) <= 0 ||
                            !/^[A-Z]{3}$/.test(offerCurrency.trim().toUpperCase())
                          }
                          className="rounded-lg bg-[#075E46] px-4 py-2 text-xs font-semibold text-white hover:bg-[#064E3B] disabled:cursor-not-allowed disabled:opacity-40"
                        >
                          {offerSubmitting ? 'Sending offer…' : 'Send offer'}
                        </button>
                      </div>
                    </form>
                  )}

                  {offerComposerError && (
                    <p role="alert" className="mt-3 text-xs text-red-600">
                      {offerComposerError}
                    </p>
                  )}
                </div>
              )}

              <div className="mx-auto mb-2 flex max-w-3xl items-center justify-between gap-3">
                <div className="min-w-0">
                  {offerNotice && (
                    <p role="status" className="truncate text-[11px] text-green-700">
                      {offerNotice}
                    </p>
                  )}
                </div>
                <button
                  type="button"
                  onClick={() => {
                    if (offerComposerVisible) {
                      setOfferComposerOpen(false)
                    } else {
                      void openOfferComposer()
                    }
                  }}
                  disabled={
                    !selectedConversation ||
                    sending ||
                    attachmentSending ||
                    voiceSending ||
                    isRecording
                  }
                  className="shrink-0 rounded-lg border border-[#075E46]/30 bg-white px-3 py-2 text-xs font-semibold text-[#075E46] hover:bg-green-50 disabled:cursor-not-allowed disabled:opacity-40"
                >
                  {offerComposerVisible ? 'Close offer' : '＋ Make offer'}
                </button>
              </div>

              <form
                onSubmit={(event) => void sendMessage(event)}
                className="mx-auto flex max-w-3xl items-end gap-3"
              >
                <input
                  ref={attachmentInputRef}
                  type="file"
                  accept=".jpg,.jpeg,.png,.webp,.gif,.mp4,.mov,.webm,.pdf,.txt,.csv,.doc,.docx,.xls,.xlsx,.ppt,.pptx"
                  onChange={selectAttachment}
                  className="hidden"
                  aria-label="Choose an attachment"
                />
                <button
                  type="button"
                  onClick={() => attachmentInputRef.current?.click()}
                  disabled={!selectedConversation || attachmentSending || sending || isRecording || voiceSending}
                  aria-label="Attach photo, video, or document"
                  title="Attach photo, video, or document"
                  className="h-12 shrink-0 rounded-xl border border-gray-200 bg-white px-3 text-sm font-semibold text-gray-700 transition hover:bg-gray-50 disabled:opacity-40"
                >
                  ＋
                </button>
                <textarea
                  value={draft}
                  onChange={(event) => {
                    const nextDraft = event.target.value
                    setDraft(nextDraft)

                    if (selectedConversationId && nextDraft.trim()) {
                      indicateTyping(selectedConversationId)
                    } else {
                      stopTypingStatus(selectedConversationId ?? undefined)
                    }
                  }}
                  onKeyDown={(event) => {
                    if (event.key === 'Enter' && !event.shiftKey) {
                      event.preventDefault()
                      event.currentTarget.form?.requestSubmit()
                    }
                  }}
                  rows={1}
                  maxLength={4000}
                  placeholder="Write a message..."
                  aria-label="Write a message"
                  className="max-h-32 min-h-[48px] min-w-0 flex-1 resize-y rounded-xl border border-gray-200 bg-[#f7f7f5] px-4 py-3 text-sm leading-6 outline-none transition placeholder:text-gray-400 focus:border-[#075E46] focus:ring-4 focus:ring-[#075E46]/10"
                />
                <button
                  type="button"
                  onClick={() => {
                    if (isRecording) {
                      stopVoiceRecording()
                    } else {
                      if (selectedConversationId) {
                        stopTypingStatus(selectedConversationId)
                      }
                      void startVoiceRecording()
                    }
                  }}
                  disabled={voiceSending || sending || attachmentSending}
                  aria-pressed={isRecording}
                  aria-label={
                    isRecording
                      ? 'Stop and send voice recording'
                      : voiceSending
                        ? 'Uploading voice message'
                        : 'Record voice message'
                  }
                  title={
                    isRecording
                      ? 'Stop and send recording'
                      : voiceSending
                        ? 'Uploading voice message'
                        : 'Record voice message'
                  }
                  className={`flex h-12 w-12 shrink-0 items-center justify-center rounded-full border shadow-sm transition focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#15803D] focus-visible:ring-offset-2 disabled:cursor-not-allowed disabled:opacity-40 ${
                    isRecording
                      ? 'animate-pulse border-red-200 bg-red-50 text-red-600 hover:bg-red-100'
                      : voiceSending
                        ? 'border-gray-200 bg-gray-100 text-gray-400'
                        : 'border-green-100 bg-green-50 text-[#075E46] hover:border-[#075E46] hover:bg-[#075E46] hover:text-white'
                  }`}
                >
                  {isRecording ? (
                    <svg
                      aria-hidden="true"
                      viewBox="0 0 24 24"
                      fill="currentColor"
                      className="h-5 w-5"
                    >
                      <rect x="6" y="6" width="12" height="12" rx="2" />
                    </svg>
                  ) : voiceSending ? (
                    <svg
                      aria-hidden="true"
                      viewBox="0 0 24 24"
                      fill="none"
                      stroke="currentColor"
                      strokeWidth="2"
                      className="h-5 w-5 animate-spin"
                    >
                      <circle cx="12" cy="12" r="9" opacity="0.25" />
                      <path d="M21 12a9 9 0 0 0-9-9" />
                    </svg>
                  ) : (
                    <svg
                      aria-hidden="true"
                      viewBox="0 0 24 24"
                      fill="none"
                      stroke="currentColor"
                      strokeWidth="1.8"
                      strokeLinecap="round"
                      strokeLinejoin="round"
                      className="h-5 w-5"
                    >
                      <rect x="9" y="2" width="6" height="13" rx="3" />
                      <path d="M5 10v2a7 7 0 0 0 14 0v-2M12 19v3M8 22h8" />
                    </svg>
                  )}
                </button>
                <button
                  type="submit"
                  disabled={!draft.trim() || sending || isRecording || voiceSending || attachmentSending}
                  className="flex h-12 shrink-0 items-center gap-2 rounded-xl bg-[#075E46] px-5 text-sm font-semibold text-white transition hover:bg-[#064E3B] disabled:cursor-not-allowed disabled:opacity-40"
                >
                  {sending ? 'Sending...' : 'Send'}
                  <span aria-hidden="true">➤</span>
                </button>
              </form>
              <p className="mx-auto mt-2 max-w-3xl text-[10px] text-gray-400">
                {isRecording
                  ? 'Recording… Select Stop to send your voice message. Maximum 3 minutes.'
                  : voiceSending
                    ? 'Uploading your private voice message…'
                    : 'Enter to send · Shift + Enter for a new line · Microphone to record an audio note'}
              </p>
            </div>
          </>
        ) : (
          <div className="flex flex-1 items-center justify-center p-8 text-center">
            <div className="max-w-md">
              <NowVSymbol />
              <p className="mt-6 text-xs font-bold uppercase tracking-[0.2em] text-[#075E46]">
                Communication without boundaries
              </p>
              <h2 className="mt-3 text-3xl font-bold tracking-tight text-gray-900">
                Your people. Your conversations.
              </h2>
              <p className="mt-4 text-sm leading-7 text-gray-500">
                Choose a conversation or find someone on NowV by their
                username. Your next conversation starts here.
              </p>
              <button
                type="button"
                onClick={() => {
                  setMarketplaceProductId(null)
                  setView('people')
                }}
                className="mt-7 rounded-xl bg-[#075E46] px-6 py-3 text-sm font-semibold text-white transition hover:bg-[#064E3B]"
              >
                Find people
              </button>
              <p className="mt-8 text-xs text-gray-400">
                NowV · Trade with Confidence. Connect with Confidence.
              </p>
            </div>
          </div>
        )}
      </section>
      {/* Mobile bottom navigation */}
      <nav
        aria-label="Mobile navigation"
        className="fixed inset-x-0 bottom-0 z-40 grid h-[calc(4.25rem+env(safe-area-inset-bottom))] grid-cols-5 border-t border-white/10 bg-[#171717] px-1 pb-[env(safe-area-inset-bottom)] pt-1 shadow-[0_-8px_24px_rgba(0,0,0,0.16)] lg:hidden"
      >
        <button
          type="button"
          onClick={() => {
            setSelectedConversation(null)
            setMarketplaceProductId(null)
            setView('chats')
          }}
          aria-label="Chats"
          aria-current={view === 'chats' ? 'page' : undefined}
          className={`flex min-w-0 flex-col items-center justify-center gap-1 rounded-lg text-[10px] font-semibold transition ${
            view === 'chats' ? 'bg-[#075E46] text-white' : 'text-white/65 hover:bg-white/10 hover:text-white'
          }`}
        >
          <span className="text-lg leading-none" aria-hidden="true">▤</span>
          <span>Chats</span>
        </button>
        <button
          type="button"
          onClick={() => {
            setSelectedConversation(null)
            setMarketplaceProductId(null)
            setView('people')
          }}
          aria-label="People"
          aria-current={view === 'people' ? 'page' : undefined}
          className={`flex min-w-0 flex-col items-center justify-center gap-1 rounded-lg text-[10px] font-semibold transition ${
            view === 'people' ? 'bg-[#075E46] text-white' : 'text-white/65 hover:bg-white/10 hover:text-white'
          }`}
        >
          <span className="text-lg leading-none" aria-hidden="true">♙</span>
          <span>People</span>
        </button>
        <button
          type="button"
          onClick={() => {
            setSelectedConversation(null)
            setSearchQuery('')
            setView('marketplace')
          }}
          aria-label="Marketplace"
          aria-current={view === 'marketplace' ? 'page' : undefined}
          className={`flex min-w-0 flex-col items-center justify-center gap-1 rounded-lg text-[10px] font-semibold transition ${
            view === 'marketplace' ? 'bg-[#075E46] text-white' : 'text-white/65 hover:bg-white/10 hover:text-white'
          }`}
        >
          <span className="text-lg leading-none" aria-hidden="true">▦</span>
          <span>Market</span>
        </button>
        <button
          type="button"
          onClick={() => {
            setSelectedConversation(null)
            setSearchQuery('')
            setMarketplaceProductId(null)
            setView('shop')
          }}
          aria-label="My Shop"
          aria-current={view === 'shop' ? 'page' : undefined}
          className={`flex min-w-0 flex-col items-center justify-center gap-1 rounded-lg text-[10px] font-semibold transition ${
            view === 'shop' ? 'bg-[#075E46] text-white' : 'text-white/65 hover:bg-white/10 hover:text-white'
          }`}
        >
          <span className="text-lg leading-none" aria-hidden="true">◈</span>
          <span>Shop</span>
        </button>
        <button
          type="button"
          onClick={() => {
            setSelectedConversation(null)
            setMarketplaceProductId(null)
            setView('profile')
          }}
          aria-label="Profile"
          aria-current={view === 'profile' ? 'page' : undefined}
          className={`flex min-w-0 flex-col items-center justify-center gap-1 rounded-lg text-[10px] font-semibold transition ${
            view === 'profile' ? 'bg-[#075E46] text-white' : 'text-white/65 hover:bg-white/10 hover:text-white'
          }`}
        >
          <span className="text-lg leading-none" aria-hidden="true">⚙</span>
          <span>Profile</span>
        </button>
      </nav>
    </main>
  )
}

export default MessagingWorkspace
