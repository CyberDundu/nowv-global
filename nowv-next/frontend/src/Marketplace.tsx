import { useEffect, useRef, useState, type FormEvent } from 'react'

export type MarketplaceSeller = {
  user_id: string
  username: string | null
  display_name: string
  shop_name: string
  shop_description: string | null
  country: string
  city: string | null
}

type ProductImage = {
  image_id: string
  url: string
  alt_text: string | null
  display_order: number
}

type ExchangeRate = {
  base_currency: string
  quote_currency: string
  rate: number
  rate_date: string
  updated_at: string
  source: string
  is_stale: boolean
}

type Product = {
  product_id: string
  seller_id: string
  name: string
  description: string | null
  price: string | number
  currency: string
  available_quantity: number
  availability_status: 'in_stock' | 'made_to_order' | 'out_of_stock'
  status?: 'draft' | 'active' | 'archived'
  images: ProductImage[]
  seller: MarketplaceSeller | null
}

type CartOffer = {
  offer_id: string
  quantity: number
  unit_price: string
  currency: string
  note: string | null
  status: 'accepted'
  created_at: string
  responded_at: string | null
}

type CartItem = {
  cart_item_id: string
  product_id: string
  quantity: number
  pricing_mode: 'listed' | 'negotiated'
  marketplace_offer_id?: string | null
  offer: CartOffer | null
  availability_issue:
    | 'product_unavailable'
    | 'out_of_stock'
    | 'quantity_exceeds_available'
    | null
  product: Product | null
}

type Cart = {
  cart_id: string
  status: 'active' | 'converted' | 'abandoned'
  items: CartItem[]
}

async function marketplaceRequest<T>(
  path: string,
  options: RequestInit = {},
): Promise<T> {
  const response = await fetch(path, {
    ...options,
    credentials: 'include',
  })
  const data: unknown = await response.json().catch(() => null)

  if (!response.ok) {
    let message = 'Unable to load marketplace information.'
    if (data && typeof data === 'object' && 'detail' in data) {
      const detail = (data as { detail: unknown }).detail
      if (typeof detail === 'string') message = detail
    }
    throw new Error(message)
  }

  return data as T
}

function formatPrice(price: string | number, currency: string) {
  const amount = Number(price)
  if (!Number.isFinite(amount)) return `${price} ${currency}`

  try {
    return new Intl.NumberFormat(undefined, {
      style: 'currency',
      currency,
      maximumFractionDigits: 2,
    }).format(amount)
  } catch {
    return `${amount.toLocaleString()} ${currency}`
  }
}

function estimatedNairaPrice(
  price: string | number,
  currency: string,
  rate: ExchangeRate | null,
) {
  if (!rate || currency.toUpperCase() !== 'CNY') return null
  const amount = Number(price)
  if (!Number.isFinite(amount) || amount < 0) return null
  return formatPrice(amount * rate.rate, 'NGN')
}

function availabilityLabel(product: Product) {
  switch (product.availability_status) {
    case 'in_stock':
      return `${product.available_quantity.toLocaleString()} available`
    case 'made_to_order':
      return 'Made to order'
    default:
      return 'Out of stock'
  }
}

function ProductImageView({
  product,
  className,
}: {
  product: Product
  className: string
}) {
  const image = product.images[0]

  if (!image) {
    return (
      <div className={`${className} flex items-center justify-center bg-[#f1f0ed] text-3xl text-gray-300`}>
        ◈
      </div>
    )
  }

  return (
    <img
      src={image.url}
      alt={image.alt_text || product.name}
      loading="lazy"
      className={`${className} object-cover`}
    />
  )
}


function ProductGallery({ product }: { product: Product }) {
  const images = product.images
  const [selection, setSelection] = useState<{
    productId: string
    index: number
  } | null>(null)
  const touchStartX = useRef<number | null>(null)

  const activeIndex =
    selection?.productId === product.product_id
      ? Math.min(selection.index, Math.max(images.length - 1, 0))
      : 0

  const selectImage = (index: number) => {
    setSelection({ productId: product.product_id, index })
  }

  if (!images.length) {
    return (
      <div className="flex h-64 w-full items-center justify-center rounded-xl bg-[#f1f0ed] text-3xl text-gray-300">
        ◈
      </div>
    )
  }

  const showPrevious = () => {
    selectImage(activeIndex === 0 ? images.length - 1 : activeIndex - 1)
  }

  const showNext = () => {
    selectImage((activeIndex + 1) % images.length)
  }

  const activeImage = images[activeIndex]

  return (
    <div className="w-full">
      <div
        className="relative overflow-hidden rounded-xl bg-[#f1f0ed] touch-pan-y"
        onTouchStart={(event) => {
          touchStartX.current = event.touches[0]?.clientX ?? null
        }}
        onTouchEnd={(event) => {
          const endX = event.changedTouches[0]?.clientX
          const startX = touchStartX.current
          touchStartX.current = null

          if (startX === null || endX === undefined) return

          const distance = endX - startX
          if (Math.abs(distance) < 40 || images.length < 2) return

          if (distance < 0) showNext()
          else showPrevious()
        }}
      >
        <img
          src={activeImage.url}
          alt={activeImage.alt_text || product.name}
          className="h-64 w-full object-contain"
        />

        {images.length > 1 && (
          <>
            <button
              type="button"
              onClick={showPrevious}
              aria-label="Previous product photo"
              className="absolute left-3 top-1/2 flex h-10 w-10 -translate-y-1/2 items-center justify-center rounded-full bg-white/90 text-xl text-gray-800 shadow transition hover:bg-white"
            >
              ‹
            </button>
            <button
              type="button"
              onClick={showNext}
              aria-label="Next product photo"
              className="absolute right-3 top-1/2 flex h-10 w-10 -translate-y-1/2 items-center justify-center rounded-full bg-white/90 text-xl text-gray-800 shadow transition hover:bg-white"
            >
              ›
            </button>
            <span className="absolute bottom-3 right-3 rounded-full bg-black/65 px-3 py-1 text-xs font-medium text-white">
              {activeIndex + 1} / {images.length}
            </span>
          </>
        )}
      </div>

      {images.length > 1 && (
        <div className="mt-3 flex gap-2 overflow-x-auto pb-1">
          {images.map((image, index) => (
            <button
              key={image.image_id}
              type="button"
              onClick={() => selectImage(index)}
              aria-label={`View product photo ${index + 1}`}
              aria-pressed={activeIndex === index}
              className={`h-16 w-16 shrink-0 overflow-hidden rounded-lg border-2 transition ${
                activeIndex === index
                  ? 'border-[#075E46]'
                  : 'border-transparent opacity-70 hover:opacity-100'
              }`}
            >
              <img
                src={image.url}
                alt={image.alt_text || `${product.name} photo ${index + 1}`}
                loading="lazy"
                className="h-full w-full object-cover"
              />
            </button>
          ))}
        </div>
      )}
    </div>
  )
}

export default function Marketplace({
  onMessageSeller,
  creatingConversation,
  onBackToChats,
  initialProductId,
  onProductSelectionChange,
}: {
  onMessageSeller: (seller: MarketplaceSeller, productId: string) => void
  creatingConversation: boolean
  onBackToChats: () => void
  initialProductId: string | null
  onProductSelectionChange: (productId: string | null) => void
}) {
  const [query, setQuery] = useState('')
  const [appliedQuery, setAppliedQuery] = useState('')
  const [products, setProducts] = useState<Product[]>([])
  const [selectedProductId, setSelectedProductId] = useState<string | null>(initialProductId)
  const [selectedProduct, setSelectedProduct] = useState<Product | null>(null)
  const [loading, setLoading] = useState(true)
  const [loadingMore, setLoadingMore] = useState(false)
  const [detailLoading, setDetailLoading] = useState(Boolean(initialProductId))
  const [error, setError] = useState('')
  const [detailError, setDetailError] = useState('')
  const [offset, setOffset] = useState(0)
  const [hasMore, setHasMore] = useState(false)
  const [exchangeRate, setExchangeRate] = useState<ExchangeRate | null>(null)
  const [exchangeRateUnavailable, setExchangeRateUnavailable] = useState(false)
  const [favoriteProducts, setFavoriteProducts] = useState<Product[]>([])
  const [favoriteIds, setFavoriteIds] = useState<Set<string>>(new Set())
  const [favoriteBusyIds, setFavoriteBusyIds] = useState<Set<string>>(new Set())
  const [favoritesLoading, setFavoritesLoading] = useState(true)
  const [favoritesError, setFavoritesError] = useState('')
  const [showFavorites, setShowFavorites] = useState(false)
  const [showCart, setShowCart] = useState(false)
  const [cart, setCart] = useState<Cart | null>(null)
  const [cartLoading, setCartLoading] = useState(true)
  const [cartError, setCartError] = useState('')
  const [cartNotice, setCartNotice] = useState('')
  const [cartBusyIds, setCartBusyIds] = useState<Set<string>>(new Set())

  useEffect(() => {
    let active = true

    marketplaceRequest<{ exchange_rate: ExchangeRate }>(
      '/api/v1/marketplace/exchange-rate',
    )
      .then((data) => {
        if (!active) return
        setExchangeRate(data.exchange_rate)
        setExchangeRateUnavailable(false)
      })
      .catch(() => {
        if (active) setExchangeRateUnavailable(true)
      })

    return () => {
      active = false
    }
  }, [])

  useEffect(() => {
    let active = true

    marketplaceRequest<{ favorites: Product[] }>(
      '/api/v1/marketplace/favorites?limit=100',
    )
      .then((data) => {
        if (!active) return
        setFavoriteProducts(data.favorites)
        setFavoriteIds(
          new Set(data.favorites.map((product) => product.product_id)),
        )
      })
      .catch((err: unknown) => {
        if (active) {
          setFavoritesError(
            err instanceof Error
              ? err.message
              : 'Unable to load your favourites.',
          )
        }
      })
      .finally(() => {
        if (active) setFavoritesLoading(false)
      })

    return () => {
      active = false
    }
  }, [])

  useEffect(() => {
    let active = true

    marketplaceRequest<{ cart: Cart | null }>('/api/v1/marketplace/cart')
      .then((data) => {
        if (active) setCart(data.cart)
      })
      .catch((err: unknown) => {
        if (active) {
          setCartError(
            err instanceof Error ? err.message : 'Unable to load your cart.',
          )
        }
      })
      .finally(() => {
        if (active) setCartLoading(false)
      })

    return () => {
      active = false
    }
  }, [])

  useEffect(() => {
    let active = true
    async function loadProducts() {
      if (offset === 0) setLoading(true)
      else setLoadingMore(true)
      setError('')

      try {
        const params = new URLSearchParams({ limit: '20', offset: String(offset) })
        if (appliedQuery) params.set('q', appliedQuery)

        const data = await marketplaceRequest<{ products: Product[] }>(
          `/api/v1/marketplace/products?${params.toString()}`,
        )

        if (!active) return
        setProducts((current) =>
          offset === 0 ? data.products : [...current, ...data.products],
        )
        setHasMore(data.products.length === 20)
      } catch (err) {
        if (active) {
          setError(err instanceof Error ? err.message : 'Unable to load products.')
        }
      } finally {
        if (active) {
          setLoading(false)
          setLoadingMore(false)
        }
      }
    }

    void loadProducts()
    return () => {
      active = false
    }
  }, [appliedQuery, offset])

  useEffect(() => {
    if (!selectedProductId) return

    let active = true

    marketplaceRequest<{ product: Product }>(
      `/api/v1/marketplace/products/${selectedProductId}`,
    )
      .then((data) => {
        if (active) setSelectedProduct(data.product)
      })
      .catch((err: unknown) => {
        if (active) {
          setDetailError(
            err instanceof Error ? err.message : 'Unable to load this product.',
          )
        }
      })
      .finally(() => {
        if (active) setDetailLoading(false)
      })

    return () => {
      active = false
    }
  }, [selectedProductId])

  function updateSelectedProduct(productId: string | null) {
    setSelectedProductId(productId)
    onProductSelectionChange(productId)
  }

  function closeProduct() {
    updateSelectedProduct(null)
    setSelectedProduct(null)
  }

  function openProduct(productId: string) {
    setSelectedProduct(null)
    setDetailError('')
    setDetailLoading(true)
    updateSelectedProduct(productId)
  }

  async function toggleFavorite(product: Product) {
    const productId = product.product_id
    if (favoriteBusyIds.has(productId)) return

    const wasFavorite = favoriteIds.has(productId)
    setFavoriteBusyIds((current) => new Set(current).add(productId))
    setFavoritesError('')

    try {
      await marketplaceRequest<{ favorited: boolean }>(
        `/api/v1/marketplace/favorites/${productId}`,
        { method: wasFavorite ? 'DELETE' : 'POST' },
      )

      if (wasFavorite) {
        setFavoriteIds((current) => {
          const next = new Set(current)
          next.delete(productId)
          return next
        })
        setFavoriteProducts((current) =>
          current.filter((item) => item.product_id !== productId),
        )
      } else {
        setFavoriteIds((current) => new Set(current).add(productId))
        setFavoriteProducts((current) => [
          product,
          ...current.filter((item) => item.product_id !== productId),
        ])
      }
    } catch (err) {
      setFavoritesError(
        err instanceof Error
          ? err.message
          : 'Unable to update your favourites.',
      )
    } finally {
      setFavoriteBusyIds((current) => {
        const next = new Set(current)
        next.delete(productId)
        return next
      })
    }
  }

  async function addToCart(product: Product) {
    const productId = product.product_id
    if (cartLoading) {
      setCartError('Your cart is still loading. Please try again shortly.')
      return
    }
    if (cartBusyIds.has(productId)) return

    const existingQuantity =
      cart?.items.find(
        (item) =>
          item.product_id === productId && item.pricing_mode === 'listed',
      )?.quantity ?? 0

    if (product.availability_status === 'out_of_stock') {
      setCartError('This product is currently out of stock.')
      return
    }

    setCartBusyIds((current) => new Set(current).add(productId))
    setCartError('')
    setCartNotice('')

    try {
      const data = await marketplaceRequest<{ cart: Cart | null }>(
        `/api/v1/marketplace/cart/items/${productId}`,
        {
          method: 'PUT',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ quantity: existingQuantity + 1 }),
        },
      )
      setCart(data.cart)
      setCartNotice(`${product.name} added to your cart.`)
    } catch (err) {
      setCartError(
        err instanceof Error ? err.message : 'Unable to add this product.',
      )
    } finally {
      setCartBusyIds((current) => {
        const next = new Set(current)
        next.delete(productId)
        return next
      })
    }
  }

  async function changeCartQuantity(item: CartItem, quantity: number) {
    if (!item.product || cartBusyIds.has(item.cart_item_id)) return

    if (quantity < 1) {
      await removeCartItem(item.cart_item_id)
      return
    }

    const cartItemId = item.cart_item_id
    setCartBusyIds((current) => new Set(current).add(cartItemId))
    setCartError('')

    try {
      const data = await marketplaceRequest<{ cart: Cart | null }>(
        `/api/v1/marketplace/cart/lines/${cartItemId}`,
        {
          method: 'PUT',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ quantity }),
        },
      )
      setCart(data.cart)
    } catch (err) {
      setCartError(
        err instanceof Error ? err.message : 'Unable to update quantity.',
      )
    } finally {
      setCartBusyIds((current) => {
        const next = new Set(current)
        next.delete(cartItemId)
        return next
      })
    }
  }

  async function removeCartItem(cartItemId: string) {
    if (cartBusyIds.has(cartItemId)) return

    setCartBusyIds((current) => new Set(current).add(cartItemId))
    setCartError('')

    try {
      const data = await marketplaceRequest<{ cart: Cart | null }>(
        `/api/v1/marketplace/cart/items/${cartItemId}`,
        { method: 'DELETE' },
      )
      setCart(data.cart)
      setCartNotice('Item removed from your cart.')
    } catch (err) {
      setCartError(
        err instanceof Error ? err.message : 'Unable to remove this item.',
      )
    } finally {
      setCartBusyIds((current) => {
        const next = new Set(current)
        next.delete(cartItemId)
        return next
      })
    }
  }

  async function clearCart() {
    if (!cart?.items.length || cartBusyIds.size > 0) return

    setCartError('')
    try {
      const data = await marketplaceRequest<{ cart: Cart | null }>(
        '/api/v1/marketplace/cart',
        { method: 'DELETE' },
      )
      setCart(data.cart)
      setCartNotice('Your cart has been cleared.')
    } catch (err) {
      setCartError(
        err instanceof Error ? err.message : 'Unable to clear your cart.',
      )
    }
  }

  function search(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setShowCart(false)
    setShowFavorites(false)
    closeProduct()
    setOffset(0)
    setProducts([])
    setAppliedQuery(query.trim().slice(0, 100))
  }

  function loadMore() {
    if (!loadingMore && hasMore) setOffset((current) => current + 20)
  }

  const visibleProducts = showFavorites ? favoriteProducts : products
  const visibleLoading = showFavorites ? favoritesLoading : loading
  const cartCount = cart?.items.reduce((total, item) => total + item.quantity, 0) ?? 0

  const cartGroups = Object.values(
    (cart?.items ?? []).reduce<Record<string, CartItem[]>>((groups, item) => {
      const sellerId = item.product?.seller_id ?? 'unavailable'
      const currency = item.pricing_mode === 'negotiated'
        ? item.offer?.currency ?? item.product?.currency ?? 'unknown'
        : item.product?.currency ?? 'unknown'
      const key = `${sellerId}:${currency}`
      groups[key] = [...(groups[key] ?? []), item]
      return groups
    }, {}),
  )

  return (
    <div className="min-h-0 flex-1 overflow-y-auto bg-[#f7f7f5]">
      <div className="mx-auto max-w-7xl px-5 py-7 sm:px-8">
        <div className="flex flex-wrap items-end justify-between gap-4">
          <div>
            <button
              type="button"
              onClick={onBackToChats}
              className="mb-4 rounded-lg border border-gray-200 bg-white px-3 py-2 text-xs font-semibold text-gray-600 hover:bg-gray-50 md:hidden"
            >
              ← Back to chats
            </button>
            <p className="text-xs font-bold uppercase tracking-[0.18em] text-[#075E46]">
              NowV Marketplace
            </p>
            <h1 className="mt-2 text-2xl font-bold tracking-tight text-gray-900 sm:text-3xl">
              Discover products worldwide
            </h1>
            <p className="mt-2 max-w-2xl text-sm leading-6 text-gray-500">
              Explore products from verified sellers and connect directly with businesses.
            </p>
          </div>
        </div>

        <div
          className="mt-6 rounded-xl border border-gray-200 bg-white px-4 py-3"
          aria-live="polite"
        >
          <p className="text-xs font-semibold uppercase tracking-wide text-gray-500">
            Today’s CNY / NGN reference rate
          </p>
          {exchangeRate ? (
            <>
              <p className="mt-1 text-lg font-bold text-gray-900">
                1 CNY = {formatPrice(exchangeRate.rate, 'NGN')}
              </p>
              <p className="mt-1 text-xs text-gray-500">
                Rate date: {exchangeRate.rate_date}
                {exchangeRate.is_stale ? ' · Showing last available rate' : ''}
              </p>
            </>
          ) : (
            <p className="mt-1 text-sm text-gray-500">
              {exchangeRateUnavailable
                ? 'Reference rate temporarily unavailable.'
                : 'Loading reference rate...'}
            </p>
          )}
          <p className="mt-1 text-xs text-gray-400">
            Indicative conversion only. Bank and payment rates may differ.
          </p>
        </div>
        <div className="mt-6 flex flex-wrap gap-2">
          <button
            type="button"
            onClick={() => {
              setShowFavorites(false)
              setShowCart(false)
            }}
            aria-pressed={!showFavorites && !showCart}
            className={`rounded-xl px-4 py-2.5 text-sm font-semibold transition ${
              !showFavorites
                ? 'bg-[#075E46] text-white'
                : 'border border-gray-200 bg-white text-gray-600 hover:bg-gray-50'
            }`}
          >
            Discover
          </button>
          <button
            type="button"
            onClick={() => {
              setShowFavorites(true)
              setShowCart(false)
            }}
            aria-pressed={showFavorites && !showCart}
            className={`rounded-xl px-4 py-2.5 text-sm font-semibold transition ${
              showFavorites && !showCart
                ? 'bg-[#075E46] text-white'
                : 'border border-gray-200 bg-white text-gray-600 hover:bg-gray-50'
            }`}
          >
            My Favourites ({favoriteIds.size})
          </button>
          <button
            type="button"
            onClick={() => {
              setShowCart(true)
              setShowFavorites(false)
              setCartNotice('')
            }}
            aria-pressed={showCart}
            className={`rounded-xl px-4 py-2.5 text-sm font-semibold transition ${
              showCart
                ? 'bg-[#075E46] text-white'
                : 'border border-gray-200 bg-white text-gray-600 hover:bg-gray-50'
            }`}
          >
            My Cart ({cartCount})
          </button>
        </div>

        {!showFavorites && !showCart && (
        <form onSubmit={search} className="mt-7 flex gap-2">
          <label className="flex min-w-0 flex-1 items-center gap-3 rounded-xl border border-gray-200 bg-white px-4 py-3 focus-within:border-[#075E46] focus-within:ring-4 focus-within:ring-green-100">
            <span className="text-lg text-gray-400" aria-hidden="true">⌕</span>
            <input
              type="search"
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              maxLength={100}
              placeholder="Search products by name..."
              aria-label="Search products"
              className="min-w-0 flex-1 bg-transparent text-sm outline-none placeholder:text-gray-400"
            />
          </label>
          <button
            type="submit"
            className="rounded-xl bg-[#075E46] px-5 py-3 text-sm font-semibold text-white transition hover:bg-[#064E3B]"
          >
            Search
          </button>
        </form>
        )}

        {!showFavorites && error && (
          <div role="alert" className="mt-5 rounded-xl bg-red-50 p-4 text-sm text-red-700">
            {error}
          </div>
        )}

        {favoritesError && !showCart && (
          <div
            role="alert"
            className="mt-5 rounded-xl bg-red-50 p-4 text-sm text-red-700"
          >
            {favoritesError}
          </div>
        )}

        {cartNotice && (
          <p role="status" className="mt-4 text-sm font-medium text-[#075E46]">
            {cartNotice}
          </p>
        )}

        {cartError && (
          <div role="alert" className="mt-4 rounded-xl bg-red-50 p-4 text-sm text-red-700">
            {cartError}
            <button
              type="button"
              onClick={() => setCartError('')}
              className="ml-3 font-semibold underline"
            >
              Dismiss
            </button>
          </div>
        )}

        {showCart ? (
          <section className="mt-7 space-y-5">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <h2 className="text-xl font-bold text-gray-900">Your cart</h2>
                <p className="mt-1 text-sm text-gray-500">
                  Products are grouped by seller. Prices remain in each seller's currency.
                </p>
              </div>
              {cart?.items.length ? (
                <button
                  type="button"
                  onClick={() => void clearCart()}
                  disabled={cartBusyIds.size > 0}
                  className="rounded-lg border border-gray-200 bg-white px-3 py-2 text-sm font-semibold text-gray-600 hover:bg-gray-50 disabled:opacity-50"
                >
                  Clear cart
                </button>
              ) : null}
            </div>

            {cartLoading ? (
              <p className="py-16 text-center text-sm text-gray-500">Loading your cart...</p>
            ) : cartGroups.length === 0 ? (
              <div className="rounded-2xl border border-dashed border-gray-300 bg-white px-6 py-16 text-center">
                <p className="text-lg font-semibold text-gray-800">Your cart is empty</p>
                <p className="mt-2 text-sm text-gray-500">
                  Discover products and add items to start building your cart.
                </p>
                <button
                  type="button"
                  onClick={() => {
                    setShowCart(false)
                    setShowFavorites(false)
                  }}
                  className="mt-5 rounded-xl bg-[#075E46] px-5 py-3 text-sm font-semibold text-white hover:bg-[#064E3B]"
                >
                  Explore products
                </button>
              </div>
            ) : (
              cartGroups.map((items) => {
                const firstProduct = items[0]?.product
                const sellerName =
                  firstProduct?.seller?.shop_name ||
                  firstProduct?.seller?.display_name ||
                  'Seller unavailable'
                const currency = items[0]?.pricing_mode === 'negotiated'
                  ? items[0]?.offer?.currency ?? firstProduct?.currency ?? ''
                  : firstProduct?.currency ?? ''
                const subtotal = items.reduce((total, item) => {
                  if (!item.product) return total
                  const unitPrice = item.pricing_mode === 'negotiated'
                    ? item.offer?.unit_price
                    : item.product.price
                  const amount = Number(unitPrice)
                  return Number.isFinite(amount)
                    ? total + amount * item.quantity
                    : total
                }, 0)

                return (
                  <section
                    key={`${firstProduct?.seller_id ?? 'unavailable'}:${currency}`}
                    className="overflow-hidden rounded-2xl border border-gray-200 bg-white"
                  >
                    <div className="border-b border-gray-100 bg-[#fafaf9] px-4 py-4 sm:px-5">
                      <p className="text-xs font-bold uppercase tracking-wide text-gray-400">
                        Seller
                      </p>
                      <h3 className="mt-1 font-semibold text-gray-900">{sellerName}</h3>
                      {currency && (
                        <p className="mt-2 text-sm font-semibold text-gray-700">
                          Seller subtotal: {formatPrice(subtotal, currency)}
                        </p>
                      )}
                    </div>

                    <div className="divide-y divide-gray-100">
                      {items.map((item) => {
                        const product = item.product
                        const busy = cartBusyIds.has(item.cart_item_id)
                        const issue = item.availability_issue
                        const effectiveCurrency = item.pricing_mode === 'negotiated'
                          ? item.offer?.currency ?? product?.currency ?? ''
                          : product?.currency ?? ''
                        const effectiveUnitPrice = item.pricing_mode === 'negotiated'
                          ? item.offer?.unit_price ?? product?.price
                          : product?.price
                        const lineSubtotal = Number(effectiveUnitPrice) * item.quantity
                        const estimate = product && effectiveCurrency && effectiveUnitPrice !== undefined
                          ? estimatedNairaPrice(
                              Number(effectiveUnitPrice) * item.quantity,
                              effectiveCurrency,
                              exchangeRate,
                            )
                          : null

                        return (
                          <div
                            key={item.cart_item_id}
                            className="flex flex-col gap-4 p-4 sm:flex-row sm:items-center sm:px-5"
                          >
                            {product ? (
                              <>
                                <div className="h-20 w-20 shrink-0 overflow-hidden rounded-xl bg-[#f1f0ed]">
                                  <ProductImageView
                                    product={product}
                                    className="h-full w-full"
                                  />
                                </div>
                                <div className="min-w-0 flex-1">
                                  <button
                                    type="button"
                                    onClick={() => openProduct(product.product_id)}
                                    className="text-left text-sm font-semibold text-gray-900 hover:text-[#075E46]"
                                  >
                                    {product.name}
                                  </button>
                                  <p className="mt-1 text-sm font-semibold text-gray-800">
                                    {formatPrice(
                                      effectiveUnitPrice ?? product.price,
                                      effectiveCurrency || product.currency,
                                    )} each
                                  </p>
                                  {Number.isFinite(lineSubtotal) && (
                                    <p className="mt-1 text-sm font-semibold text-gray-700">
                                      Line subtotal: {formatPrice(lineSubtotal, effectiveCurrency || product.currency)}
                                    </p>
                                  )}
                                  {item.pricing_mode === 'negotiated' && (
                                    <p className="mt-1 text-xs font-medium text-[#075E46]">
                                      Accepted negotiated price · {item.offer?.quantity ?? item.quantity} units
                                    </p>
                                  )}
                                  {estimate && (
                                    <p className="mt-1 text-xs text-gray-500">
                                      ≈ {estimate} estimated for this line
                                    </p>
                                  )}
                                  {issue && (
                                    <p className="mt-2 text-xs font-semibold text-red-600">
                                      {issue === 'product_unavailable'
                                        ? 'This product is no longer available.'
                                        : issue === 'out_of_stock'
                                          ? 'This product is now out of stock.'
                                          : 'Your quantity exceeds the seller’s current stock.'}
                                    </p>
                                  )}
                                </div>
                                <div className="flex items-center justify-between gap-4 sm:justify-end">
                                  {item.pricing_mode === 'negotiated' ? (
                                    <p className="text-sm font-semibold text-gray-700">
                                      Agreed quantity: {item.offer?.quantity ?? item.quantity}
                                    </p>
                                  ) : (
                                    <div className="flex items-center gap-2">
                                      <button
                                        type="button"
                                        onClick={() => void changeCartQuantity(item, item.quantity - 1)}
                                        disabled={busy}
                                        aria-label={`Decrease quantity of ${product.name}`}
                                        className="h-9 w-9 rounded-lg border border-gray-200 text-lg disabled:opacity-50"
                                      >
                                        −
                                      </button>
                                      <span className="min-w-8 text-center text-sm font-semibold tabular-nums">
                                        {item.quantity}
                                      </span>
                                      <button
                                        type="button"
                                        onClick={() => void changeCartQuantity(item, item.quantity + 1)}
                                        disabled={busy || issue !== null}
                                        aria-label={`Increase quantity of ${product.name}`}
                                        className="h-9 w-9 rounded-lg border border-gray-200 text-lg disabled:opacity-50"
                                      >
                                        +
                                      </button>
                                    </div>
                                  )}
                                  <button
                                    type="button"
                                    onClick={() => void removeCartItem(item.cart_item_id)}
                                    disabled={busy}
                                    className="text-sm font-semibold text-red-600 hover:text-red-700 disabled:opacity-50"
                                  >
                                    Remove
                                  </button>
                                </div>
                              </>
                            ) : (
                              <div className="flex-1">
                                <p className="text-sm font-semibold text-gray-900">
                                  Unavailable product
                                </p>
                                <p className="mt-1 text-xs text-red-600">
                                  This listing can no longer be loaded.
                                </p>
                                <button
                                  type="button"
                                  onClick={() => void removeCartItem(item.cart_item_id)}
                                  disabled={busy}
                                  className="mt-2 text-sm font-semibold text-red-600"
                                >
                                  Remove
                                </button>
                              </div>
                            )}
                          </div>
                        )
                      })}
                    </div>
                  </section>
                )
              })
            )}

            <p className="text-xs leading-5 text-gray-500">
              Subtotals are indicative and exclude shipping, taxes and payment fees.
              Currency totals are kept separate. Availability is checked again when
              an order is prepared; adding an item does not reserve stock.
            </p>
          </section>
        ) : visibleLoading ? (
          <div className="py-20 text-center text-sm text-gray-500">
            Loading products...
          </div>
        ) : visibleProducts.length === 0 &&
          !(showFavorites ? favoritesError : error) ? (
          <div className="mt-8 rounded-2xl border border-dashed border-gray-300 bg-white px-6 py-16 text-center">
            <p className="text-lg font-semibold text-gray-800">
              {showFavorites ? 'No saved favourites yet' : 'No products found'}
            </p>
            <p className="mt-2 text-sm text-gray-500">
              {showFavorites
                ? 'Tap the heart on a product to save it here.'
                : 'Try another search, or check back as sellers add products.'}
            </p>
          </div>
        ) : (
          <>
            <div className="mt-7 grid grid-cols-1 gap-5 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
              {visibleProducts.map((product) => {
                const isFavorite = favoriteIds.has(product.product_id)
                const isBusy = favoriteBusyIds.has(product.product_id)

                return (
                  <article
                    key={product.product_id}
                    className="overflow-hidden rounded-2xl border border-gray-200 bg-white transition hover:-translate-y-0.5 hover:border-green-200 hover:shadow-md"
                  >
                    <div className="relative">
                      <ProductImageView
                        product={product}
                        className="h-48 w-full"
                      />
                      <button
                        type="button"
                        disabled={isBusy || favoritesLoading}
                        onClick={() => void toggleFavorite(product)}
                        aria-label={
                          isFavorite
                            ? `Remove ${product.name} from favourites`
                            : `Save ${product.name} to favourites`
                        }
                        aria-pressed={isFavorite}
                        className="absolute right-3 top-3 flex h-10 w-10 items-center justify-center rounded-full bg-white/95 text-2xl text-[#B42342] shadow transition hover:bg-white disabled:opacity-50"
                      >
                        {isBusy ? '…' : isFavorite ? '♥' : '♡'}
                      </button>
                    </div>

                    <button
                      type="button"
                      onClick={() => openProduct(product.product_id)}
                      className="block w-full p-4 text-left"
                    >
                      <p className="line-clamp-2 min-h-10 text-sm font-semibold text-gray-900">
                        {product.name}
                      </p>
                      <p className="mt-3 text-lg font-bold text-[#171717]">
                        {formatPrice(product.price, product.currency)}
                      </p>
                      {estimatedNairaPrice(product.price, product.currency, exchangeRate) && (
                        <p className="mt-1 text-xs font-medium text-gray-500">
                          ≈ {estimatedNairaPrice(product.price, product.currency, exchangeRate)} estimated
                        </p>
                      )}
                      <p className="mt-1 text-xs text-gray-500">
                        {availabilityLabel(product)}
                      </p>
                      <div className="mt-4 border-t border-gray-100 pt-3">
                        <p className="truncate text-xs font-semibold text-gray-700">
                          {product.seller?.shop_name || product.seller?.display_name || 'Verified seller'}
                        </p>
                        <p className="mt-1 truncate text-xs text-gray-400">
                          {[product.seller?.city, product.seller?.country].filter(Boolean).join(', ')}
                        </p>
                      </div>
                    </button>
                    <div className="px-4 pb-4">
                      <button
                        type="button"
                        onClick={() => void addToCart(product)}
                        disabled={
                          cartLoading ||
                          product.availability_status === 'out_of_stock' ||
                          cartBusyIds.has(product.product_id)
                        }
                        className="w-full rounded-xl border border-[#075E46] px-4 py-2.5 text-sm font-semibold text-[#075E46] transition hover:bg-green-50 disabled:cursor-not-allowed disabled:opacity-40"
                      >
                        {cartBusyIds.has(product.product_id)
                          ? 'Adding...'
                          : product.availability_status === 'out_of_stock'
                            ? 'Out of stock'
                            : 'Add to cart'}
                      </button>
                    </div>
                  </article>
                )
              })}
            </div>

            {!showFavorites && hasMore && (
              <div className="mt-8 text-center">
                <button
                  type="button"
                  onClick={loadMore}
                  disabled={loadingMore}
                  className="rounded-xl border border-gray-300 bg-white px-6 py-3 text-sm font-semibold text-gray-700 transition hover:bg-gray-50 disabled:opacity-50"
                >
                  {loadingMore ? 'Loading...' : 'Load more products'}
                </button>
              </div>
            )}
          </>
        )}
      </div>

      {selectedProductId && (
        <div
          className="fixed inset-0 z-50 flex items-end justify-center bg-black/40 p-0 sm:items-center sm:p-5"
          role="presentation"
          onMouseDown={(event) => {
            if (event.target === event.currentTarget) closeProduct()
          }}
        >
          <section
            role="dialog"
            aria-modal="true"
            aria-labelledby="marketplace-product-title"
            className="max-h-[92dvh] w-full max-w-3xl overflow-y-auto rounded-t-2xl bg-white p-5 shadow-2xl sm:rounded-2xl sm:p-7"
          >
            <div className="flex items-center justify-between">
              <p className="text-xs font-bold uppercase tracking-[0.16em] text-[#075E46]">
                Product details
              </p>
              <button
                type="button"
                onClick={closeProduct}
                aria-label="Close product details"
                className="rounded-lg px-3 py-2 text-lg text-gray-500 hover:bg-gray-100"
              >
                ✕
              </button>
            </div>

            {detailLoading ? (
              <p className="py-16 text-center text-sm text-gray-500">Loading product...</p>
            ) : detailError ? (
              <p role="alert" className="py-10 text-sm text-red-600">{detailError}</p>
            ) : selectedProduct ? (
              <div className="mt-5 grid gap-6 sm:grid-cols-2">
                <div>
                  <ProductGallery product={selectedProduct} />
                </div>
                <div>
                  <div className="flex items-start justify-between gap-3">
                    <h2 id="marketplace-product-title" className="text-xl font-bold text-gray-900">
                      {selectedProduct.name}
                    </h2>
                    <button
                      type="button"
                      disabled={
                        favoritesLoading ||
                        favoriteBusyIds.has(selectedProduct.product_id)
                      }
                      onClick={() => void toggleFavorite(selectedProduct)}
                      aria-label={
                        favoriteIds.has(selectedProduct.product_id)
                          ? 'Remove product from favourites'
                          : 'Save product to favourites'
                      }
                      aria-pressed={favoriteIds.has(selectedProduct.product_id)}
                      className="flex h-10 w-10 shrink-0 items-center justify-center rounded-full border border-gray-200 text-2xl text-[#B42342] transition hover:bg-gray-50 disabled:opacity-50"
                    >
                      {favoriteBusyIds.has(selectedProduct.product_id)
                        ? '…'
                        : favoriteIds.has(selectedProduct.product_id)
                          ? '♥'
                          : '♡'}
                    </button>
                  </div>
                  <p className="mt-3 text-2xl font-bold text-gray-900">
                    {formatPrice(selectedProduct.price, selectedProduct.currency)}
                  </p>
                  {estimatedNairaPrice(
                    selectedProduct.price,
                    selectedProduct.currency,
                    exchangeRate,
                  ) && (
                    <p className="mt-1 text-sm font-medium text-gray-500">
                      ≈ {estimatedNairaPrice(
                        selectedProduct.price,
                        selectedProduct.currency,
                        exchangeRate,
                      )} estimated
                    </p>
                  )}
                  <p className="mt-2 text-sm text-gray-500">
                    {availabilityLabel(selectedProduct)}
                  </p>
                  {selectedProduct.description && (
                    <p className="mt-5 whitespace-pre-wrap text-sm leading-6 text-gray-600">
                      {selectedProduct.description}
                    </p>
                  )}

                  {selectedProduct.seller && (
                    <div className="mt-6 rounded-xl bg-[#f7f7f5] p-4">
                      <p className="text-xs font-bold uppercase tracking-wide text-gray-400">
                        Seller
                      </p>
                      <p className="mt-2 font-semibold text-gray-900">
                        {selectedProduct.seller.shop_name}
                      </p>
                      <p className="mt-1 text-sm text-gray-600">
                        {selectedProduct.seller.display_name}
                        {selectedProduct.seller.username
                          ? ` · @${selectedProduct.seller.username}`
                          : ''}
                      </p>
                      <p className="mt-1 text-xs text-gray-500">
                        {[selectedProduct.seller.city, selectedProduct.seller.country]
                          .filter(Boolean)
                          .join(', ')}
                      </p>
                      {selectedProduct.seller.shop_description && (
                        <p className="mt-3 text-sm leading-5 text-gray-600">
                          {selectedProduct.seller.shop_description}
                        </p>
                      )}
                    </div>
                  )}

                  <button
                    type="button"
                    onClick={() => void addToCart(selectedProduct)}
                    disabled={
                      cartLoading ||
                      selectedProduct.availability_status === 'out_of_stock' ||
                      cartBusyIds.has(selectedProduct.product_id)
                    }
                    className="mt-6 w-full rounded-xl border border-[#075E46] px-5 py-3 text-sm font-semibold text-[#075E46] transition hover:bg-green-50 disabled:cursor-not-allowed disabled:opacity-40"
                  >
                    {cartBusyIds.has(selectedProduct.product_id)
                      ? 'Adding...'
                      : selectedProduct.availability_status === 'out_of_stock'
                        ? 'Out of stock'
                        : 'Add to cart'}
                  </button>
                  {selectedProduct.seller && (
                    <button
                      type="button"
                      disabled={creatingConversation}
                      onClick={() =>
                        onMessageSeller(
                          selectedProduct.seller!,
                          selectedProduct.product_id,
                        )
                      }
                      className="mt-5 w-full rounded-xl bg-[#075E46] px-5 py-3 text-sm font-semibold text-white transition hover:bg-[#064E3B] disabled:opacity-50"
                    >
                      {creatingConversation ? 'Opening chat...' : 'Message Seller & Share Product'}
                    </button>
                  )}
                </div>
              </div>
            ) : null}
          </section>
        </div>
      )}
    </div>
  )
}
