import { useEffect, useState, type FormEvent } from 'react'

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

async function marketplaceRequest<T>(path: string): Promise<T> {
  const response = await fetch(path, { credentials: 'include' })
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

export default function Marketplace({
  onMessageSeller,
  creatingConversation,
  onBackToChats,
}: {
  onMessageSeller: (seller: MarketplaceSeller, productId: string) => void
  creatingConversation: boolean
  onBackToChats: () => void
}) {
  const [query, setQuery] = useState('')
  const [appliedQuery, setAppliedQuery] = useState('')
  const [products, setProducts] = useState<Product[]>([])
  const [selectedProductId, setSelectedProductId] = useState<string | null>(null)
  const [selectedProduct, setSelectedProduct] = useState<Product | null>(null)
  const [loading, setLoading] = useState(true)
  const [loadingMore, setLoadingMore] = useState(false)
  const [detailLoading, setDetailLoading] = useState(false)
  const [error, setError] = useState('')
  const [detailError, setDetailError] = useState('')
  const [offset, setOffset] = useState(0)
  const [hasMore, setHasMore] = useState(false)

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

  function openProduct(productId: string) {
    setSelectedProduct(null)
    setDetailError('')
    setDetailLoading(true)
    setSelectedProductId(productId)
  }

  function search(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setSelectedProductId(null)
    setOffset(0)
    setProducts([])
    setAppliedQuery(query.trim().slice(0, 100))
  }

  function loadMore() {
    if (!loadingMore && hasMore) setOffset((current) => current + 20)
  }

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
            <p className="text-xs font-bold uppercase tracking-[0.18em] text-[#15803D]">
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

        <form onSubmit={search} className="mt-7 flex gap-2">
          <label className="flex min-w-0 flex-1 items-center gap-3 rounded-xl border border-gray-200 bg-white px-4 py-3 focus-within:border-[#15803D] focus-within:ring-4 focus-within:ring-green-100">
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
            className="rounded-xl bg-[#15803D] px-5 py-3 text-sm font-semibold text-white transition hover:bg-[#166534]"
          >
            Search
          </button>
        </form>

        {error && (
          <div role="alert" className="mt-5 rounded-xl bg-red-50 p-4 text-sm text-red-700">
            {error}
          </div>
        )}

        {loading ? (
          <div className="py-20 text-center text-sm text-gray-500">
            Loading products...
          </div>
        ) : products.length === 0 && !error ? (
          <div className="mt-8 rounded-2xl border border-dashed border-gray-300 bg-white px-6 py-16 text-center">
            <p className="text-lg font-semibold text-gray-800">No products found</p>
            <p className="mt-2 text-sm text-gray-500">
              Try another search, or check back as sellers add products.
            </p>
          </div>
        ) : (
          <>
            <div className="mt-7 grid grid-cols-1 gap-5 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
              {products.map((product) => (
                <button
                  key={product.product_id}
                  type="button"
                  onClick={() => openProduct(product.product_id)}
                  className="overflow-hidden rounded-2xl border border-gray-200 bg-white text-left transition hover:-translate-y-0.5 hover:border-green-200 hover:shadow-md"
                >
                  <ProductImageView
                    product={product}
                    className="h-48 w-full"
                  />
                  <div className="p-4">
                    <p className="line-clamp-2 min-h-10 text-sm font-semibold text-gray-900">
                      {product.name}
                    </p>
                    <p className="mt-3 text-lg font-bold text-[#171717]">
                      {formatPrice(product.price, product.currency)}
                    </p>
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
                  </div>
                </button>
              ))}
            </div>

            {hasMore && (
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
            if (event.target === event.currentTarget) setSelectedProductId(null)
          }}
        >
          <section
            role="dialog"
            aria-modal="true"
            aria-labelledby="marketplace-product-title"
            className="max-h-[92dvh] w-full max-w-3xl overflow-y-auto rounded-t-2xl bg-white p-5 shadow-2xl sm:rounded-2xl sm:p-7"
          >
            <div className="flex items-center justify-between">
              <p className="text-xs font-bold uppercase tracking-[0.16em] text-[#15803D]">
                Product details
              </p>
              <button
                type="button"
                onClick={() => setSelectedProductId(null)}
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
                  <ProductImageView
                    product={selectedProduct}
                    className="h-64 w-full rounded-xl"
                  />
                </div>
                <div>
                  <h2 id="marketplace-product-title" className="text-xl font-bold text-gray-900">
                    {selectedProduct.name}
                  </h2>
                  <p className="mt-3 text-2xl font-bold text-gray-900">
                    {formatPrice(selectedProduct.price, selectedProduct.currency)}
                  </p>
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
                      className="mt-5 w-full rounded-xl bg-[#15803D] px-5 py-3 text-sm font-semibold text-white transition hover:bg-[#166534] disabled:opacity-50"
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
