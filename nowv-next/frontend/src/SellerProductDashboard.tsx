import { useEffect, useState, type FormEvent } from 'react'

type ProductImage = {
  image_id: string
  url: string
  alt_text: string | null
  display_order: number
}

type Product = {
  product_id: string
  name: string
  description: string | null
  price: string | number
  currency: string
  available_quantity: number
  availability_status: 'in_stock' | 'made_to_order' | 'out_of_stock'
  status: 'draft' | 'active' | 'archived'
  images: ProductImage[]
}

type ProductForm = {
  name: string
  description: string
  price: string
  currency: string
  available_quantity: string
  availability_status: Product['availability_status']
}

const emptyForm: ProductForm = {
  name: '',
  description: '',
  price: '',
  currency: 'USD',
  available_quantity: '1',
  availability_status: 'in_stock',
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers)
  if (init.body && !(init.body instanceof FormData) && !headers.has('Content-Type')) {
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

function priceLabel(product: Product) {
  const amount = Number(product.price)
  try {
    return new Intl.NumberFormat(undefined, {
      style: 'currency',
      currency: product.currency,
      maximumFractionDigits: 2,
    }).format(amount)
  } catch {
    return `${product.price} ${product.currency}`
  }
}

export default function SellerProductDashboard() {
  const [products, setProducts] = useState<Product[]>([])
  const [form, setForm] = useState<ProductForm>(emptyForm)
  const [editingId, setEditingId] = useState<string | null>(null)
  const [imageFile, setImageFile] = useState<File | null>(null)
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [actionId, setActionId] = useState('')
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')

  async function loadProducts() {
    const data = await request<{ products: Product[] }>(
      '/api/v1/marketplace/my-products?limit=100',
    )
    setProducts(data.products)
  }

  useEffect(() => {
    let active = true
    request<{ products: Product[] }>('/api/v1/marketplace/my-products?limit=100')
      .then((data) => {
        if (active) setProducts(data.products)
      })
      .catch((err: unknown) => {
        if (active) setError(err instanceof Error ? err.message : 'Unable to load your products.')
      })
      .finally(() => {
        if (active) setLoading(false)
      })
    return () => {
      active = false
    }
  }, [])

  function editProduct(product: Product) {
    setEditingId(product.product_id)
    setForm({
      name: product.name,
      description: product.description ?? '',
      price: String(product.price),
      currency: product.currency,
      available_quantity: String(product.available_quantity),
      availability_status: product.availability_status,
    })
    setImageFile(null)
    setError('')
    setMessage('')
  }

  function resetForm() {
    setEditingId(null)
    setForm(emptyForm)
    setImageFile(null)
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setSaving(true)
    setError('')
    setMessage('')

    const quantity = Number(form.available_quantity)
    if (!Number.isInteger(quantity) || quantity < 0) {
      setError('Enter a whole-number quantity of zero or more.')
      setSaving(false)
      return
    }
    if (form.availability_status === 'in_stock' && quantity < 1) {
      setError('In-stock products must have at least one available unit.')
      setSaving(false)
      return
    }
    if (form.availability_status === 'out_of_stock' && quantity !== 0) {
      setError('Out-of-stock products must have a quantity of zero.')
      setSaving(false)
      return
    }
    if (form.currency.trim().length !== 3) {
      setError('Enter a three-letter currency code, such as USD or NGN.')
      setSaving(false)
      return
    }

    const payload = {
      name: form.name.trim(),
      description: form.description.trim() || null,
      price: form.price,
      currency: form.currency.trim().toUpperCase(),
      available_quantity: quantity,
      availability_status: form.availability_status,
    }

    try {
      const path = editingId
        ? `/api/v1/marketplace/products/${editingId}`
        : '/api/v1/marketplace/products'
      const result = await request<{ product: Product }>(path, {
        method: editingId ? 'PATCH' : 'POST',
        body: JSON.stringify(payload),
      })

      if (imageFile) {
        const body = new FormData()
        body.append('file', imageFile)
        await request<{ image: ProductImage }>(
          `/api/v1/marketplace/products/${result.product.product_id}/images`,
          { method: 'POST', body },
        )
      }

      resetForm()
      setMessage(editingId ? 'Product updated successfully.' : 'Draft product created successfully.')
      await loadProducts()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to save this product.')
    } finally {
      setSaving(false)
    }
  }

  async function productAction(product: Product, action: 'publish' | 'archive') {
    setActionId(`${product.product_id}:${action}`)
    setError('')
    setMessage('')
    try {
      await request<{ product: Product }>(
        `/api/v1/marketplace/products/${product.product_id}/${action}`,
        { method: 'POST' },
      )
      setMessage(action === 'publish' ? 'Product published.' : 'Product archived.')
      await loadProducts()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to update this product.')
    } finally {
      setActionId('')
    }
  }

  async function deleteImage(product: Product, image: ProductImage) {
    setActionId(`${image.image_id}:delete`)
    setError('')
    setMessage('')
    try {
      await request<{ deleted: boolean }>(
        `/api/v1/marketplace/products/${product.product_id}/images/${image.image_id}`,
        { method: 'DELETE' },
      )
      setMessage('Product image removed.')
      await loadProducts()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to remove this image.')
    } finally {
      setActionId('')
    }
  }

  const fieldClass = 'mt-2 w-full rounded-xl border border-gray-200 bg-white px-3 py-3 text-sm outline-none focus:border-[#15803D] focus:ring-2 focus:ring-green-100'

  return (
    <section className="mt-7 border-t border-gray-200 pt-7">
      <div>
        <p className="text-xs font-bold uppercase tracking-[0.16em] text-[#15803D]">Seller workspace</p>
        <h3 className="mt-2 text-xl font-bold text-gray-900">Your products</h3>
        <p className="mt-1 text-sm leading-6 text-gray-500">
          Create drafts, add product photos, and publish listings for buyers worldwide.
        </p>
      </div>

      {error && <p role="alert" className="mt-4 rounded-xl bg-red-50 p-3 text-sm text-red-700">{error}</p>}
      {message && <p role="status" className="mt-4 rounded-xl bg-green-50 p-3 text-sm text-green-800">{message}</p>}

      <form onSubmit={submit} className="mt-6 rounded-2xl border border-gray-200 bg-[#fafaf9] p-5">
        <h4 className="font-bold text-gray-900">{editingId ? 'Edit product' : 'Add a product'}</h4>
        <div className="mt-4 grid gap-4 sm:grid-cols-2">
          <label className="block sm:col-span-2">
            <span className="text-xs font-semibold text-gray-600">Product name *</span>
            <input required maxLength={160} value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} className={fieldClass} />
          </label>
          <label className="block">
            <span className="text-xs font-semibold text-gray-600">Price *</span>
            <input required type="number" min="0.000001" step="0.000001" value={form.price} onChange={(e) => setForm({ ...form, price: e.target.value })} className={fieldClass} />
          </label>
          <label className="block">
            <span className="text-xs font-semibold text-gray-600">Currency *</span>
            <input required minLength={3} maxLength={3} value={form.currency} onChange={(e) => setForm({ ...form, currency: e.target.value.toUpperCase() })} className={fieldClass} />
          </label>
          <label className="block">
            <span className="text-xs font-semibold text-gray-600">Available quantity *</span>
            <input required type="number" min="0" step="1" value={form.available_quantity} onChange={(e) => setForm({ ...form, available_quantity: e.target.value })} className={fieldClass} />
          </label>
          <label className="block">
            <span className="text-xs font-semibold text-gray-600">Availability *</span>
            <select value={form.availability_status} onChange={(e) => setForm({ ...form, availability_status: e.target.value as ProductForm['availability_status'] })} className={fieldClass}>
              <option value="in_stock">In stock</option>
              <option value="made_to_order">Made to order</option>
              <option value="out_of_stock">Out of stock</option>
            </select>
          </label>
          <label className="block sm:col-span-2">
            <span className="text-xs font-semibold text-gray-600">Description</span>
            <textarea rows={4} maxLength={4000} value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} className={fieldClass} />
          </label>
          <label className="block sm:col-span-2">
            <span className="text-xs font-semibold text-gray-600">
              Product photo {editingId ? '(optional)' : '(recommended)'}
            </span>
            <input type="file" accept="image/jpeg,image/png,image/webp" onChange={(e) => setImageFile(e.target.files?.[0] ?? null)} className="mt-2 block w-full text-sm text-gray-600 file:mr-3 file:rounded-lg file:border-0 file:bg-green-50 file:px-4 file:py-2 file:text-xs file:font-semibold file:text-[#166534]" />
            <span className="mt-1 block text-xs text-gray-400">JPEG, PNG or WebP. Maximum 5 MiB per image. You can add more images after saving.</span>
          </label>
        </div>
        <div className="mt-5 flex flex-wrap gap-2">
          <button type="submit" disabled={saving} className="rounded-xl bg-[#15803D] px-5 py-3 text-sm font-semibold text-white hover:bg-[#166534] disabled:opacity-50">
            {saving ? 'Saving...' : editingId ? 'Save changes' : 'Create draft'}
          </button>
          {editingId && (
            <button type="button" onClick={resetForm} className="rounded-xl border border-gray-200 px-5 py-3 text-sm font-semibold text-gray-600 hover:bg-white">
              Cancel
            </button>
          )}
        </div>
      </form>

      <div className="mt-7">
        <div className="flex items-center justify-between gap-3">
          <h4 className="font-bold text-gray-900">Your listings</h4>
          <span className="text-xs text-gray-400">{products.length} products</span>
        </div>

        {loading ? (
          <p className="py-10 text-center text-sm text-gray-500">Loading your products...</p>
        ) : products.length === 0 ? (
          <p className="mt-4 rounded-xl border border-dashed border-gray-300 bg-white p-8 text-center text-sm text-gray-500">
            You haven't added any products yet. Create your first draft above.
          </p>
        ) : (
          <div className="mt-4 space-y-4">
            {products.map((product) => (
              <article key={product.product_id} className="rounded-2xl border border-gray-200 bg-white p-4 sm:p-5">
                <div className="flex flex-wrap items-start gap-4">
                  {product.images[0] ? (
                    <img src={product.images[0].url} alt={product.images[0].alt_text || product.name} className="h-20 w-20 rounded-xl bg-gray-100 object-cover" />
                  ) : (
                    <div className="flex h-20 w-20 items-center justify-center rounded-xl bg-gray-100 text-2xl text-gray-300">◈</div>
                  )}
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <h5 className="font-bold text-gray-900">{product.name}</h5>
                      <span className={`rounded-full px-2.5 py-1 text-[11px] font-semibold capitalize ${product.status === 'active' ? 'bg-green-50 text-green-800' : product.status === 'archived' ? 'bg-gray-100 text-gray-600' : 'bg-amber-50 text-amber-800'}`}>
                        {product.status}
                      </span>
                    </div>
                    <p className="mt-1 text-sm font-semibold text-gray-800">{priceLabel(product)}</p>
                    <p className="mt-1 text-xs text-gray-500">{product.availability_status.replaceAll('_', ' ')} · {product.available_quantity} available</p>
                    <p className="mt-1 text-xs text-gray-400">{product.images.length} of 8 photos</p>
                  </div>
                </div>

                {product.status !== 'archived' && (
                  <div className="mt-4 flex flex-wrap gap-2 border-t border-gray-100 pt-4">
                    <button type="button" onClick={() => editProduct(product)} className="rounded-lg border border-gray-200 px-3 py-2 text-xs font-semibold text-gray-700 hover:bg-gray-50">Edit</button>
                    {product.images.length < 8 && (
                      <label className="cursor-pointer rounded-lg border border-gray-200 px-3 py-2 text-xs font-semibold text-gray-700 hover:bg-gray-50">
                        Add photo
                        <input type="file" accept="image/jpeg,image/png,image/webp" className="hidden" onChange={async (e) => {
                          const file = e.target.files?.[0]
                          e.target.value = ''
                          if (!file) return
                          setActionId(`${product.product_id}:image`)
                          setError('')
                          setMessage('')
                          try {
                            const body = new FormData()
                            body.append('file', file)
                            await request<{ image: ProductImage }>(`/api/v1/marketplace/products/${product.product_id}/images`, { method: 'POST', body })
                            setMessage('Product photo added.')
                            await loadProducts()
                          } catch (err) {
                            setError(err instanceof Error ? err.message : 'Unable to upload this photo.')
                          } finally {
                            setActionId('')
                          }
                        }} />
                      </label>
                    )}
                    {product.status === 'draft' && (
                      <button type="button" disabled={actionId === `${product.product_id}:publish` || product.images.length === 0} onClick={() => void productAction(product, 'publish')} className="rounded-lg bg-[#15803D] px-3 py-2 text-xs font-semibold text-white hover:bg-[#166534] disabled:cursor-not-allowed disabled:opacity-40">
                        {actionId === `${product.product_id}:publish` ? 'Publishing...' : 'Publish'}
                      </button>
                    )}
                    <button type="button" disabled={Boolean(actionId)} onClick={() => void productAction(product, 'archive')} className="rounded-lg border border-red-200 px-3 py-2 text-xs font-semibold text-red-700 hover:bg-red-50 disabled:opacity-50">
                      Archive
                    </button>
                  </div>
                )}

                {product.images.length > 0 && (
                  <div className="mt-3 flex flex-wrap gap-2">
                    {product.images.map((image) => (
                      <div key={image.image_id} className="relative">
                        <img src={image.url} alt={image.alt_text || product.name} className="h-14 w-14 rounded-lg object-cover" />
                        {product.status !== 'archived' &&
                          (product.status !== 'active' || product.images.length > 1) && (
                          <button type="button" disabled={Boolean(actionId)} onClick={() => void deleteImage(product, image)} aria-label="Remove product photo" title="Remove photo" className="absolute -right-2 -top-2 flex h-6 w-6 items-center justify-center rounded-full bg-gray-900 text-xs text-white disabled:opacity-50">×</button>
                        )}
                      </div>
                    ))}
                  </div>
                )}
              </article>
            ))}
          </div>
        )}
      </div>
    </section>
  )
}
