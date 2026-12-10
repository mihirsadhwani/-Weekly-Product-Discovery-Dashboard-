// Server-only — uses Node.js 'fs'. Never import from client components.
import fs from 'fs'
import path from 'path'
import type { Product, ProductsData, NewTodayData, TrendsData, FreshFindsData } from '@/types/product'

// On Vercel (and locally) data lives in public/data/ inside the Next.js project.
// GitHub Actions copies output/*.json → phase4_frontend/public/data/ after each run.
const DATA_DIR = path.join(process.cwd(), 'public', 'data')

// Latest published data is read from the repo's main branch so the pipeline's commits show up
// without a redeploy. Cached for an hour and purged by the Refresh button (tag 'data');
// falls back to the bundled copy when GitHub is unreachable.
export const DATA_TAG = 'data'
const REMOTE_BASE =
  process.env.DATA_BASE_URL ??
  'https://raw.githubusercontent.com/mihirsadhwani/-Weekly-Product-Discovery-Dashboard-/main/phase4_frontend/public/data'

async function readJson<T>(file: string): Promise<T | null> {
  // In local development, prefer local public/data/*.json so local pipeline updates show immediately
  if (process.env.NODE_ENV === 'development' && !process.env.DATA_BASE_URL) {
    try {
      return JSON.parse(fs.readFileSync(path.join(DATA_DIR, file), 'utf-8')) as T
    } catch { /* fall through to remote */ }
  }
  try {
    const res = await fetch(`${REMOTE_BASE}/${file}`, { next: { revalidate: 3600, tags: [DATA_TAG] } })
    if (res.ok) return (await res.json()) as T
  } catch { /* fall through to bundled copy */ }
  try {
    return JSON.parse(fs.readFileSync(path.join(DATA_DIR, file), 'utf-8')) as T
  } catch {
    return null
  }
}

// Legacy demo records contain generated ratings and historical prices. Do not expose
// those as observed facts. Keep listing prices, and only retain verified provenance.
function auditedProduct(p: Omit<Product, 'id'> & {data_provenance?: string; from_backup?: boolean}, id: string): Product {
  if (p.data_provenance === 'observed_listing_v1' && !p.from_backup) return { ...p, id }
  return { ...p, id, rating: null, review_count: null, previous_price: null,
    price_change: null, price_change_pct: null, lowest_price_6w: null, highest_price_6w: null,
    price_history: [], is_vfm: false, vfm_score: 0, price_prediction: null, comparisons: [],
    analysis: { ...p.analysis, top_quote: '' } }
}

export async function getProductsData(): Promise<ProductsData> {
  const data = await readJson<Omit<ProductsData, 'products'> & { products: Omit<Product, 'id'>[] }>('products.json')
  if (!data) return { last_updated: null, total_products: 0, products: [] }
  const products: Product[] = data.products.map((p, i) => auditedProduct(p, String(i)))
  return { ...data, products }
}

export async function getDealsPoolData(): Promise<{ date?: string; total_products: number; products: Product[] }> {
  const data = await readJson<{ date?: string; total_products: number; products: Omit<Product, 'id'>[] }>('deals_finds.json')
  if (!data) return { total_products: 0, products: [] }
  const products: Product[] = data.products.map((p, i) => auditedProduct(p, `pool-${i}`))
  return { ...data, products }
}

export async function getProductById(id: string): Promise<Product | null> {
  const { products } = await getProductsData()
  return products.find(p => p.id === id) ?? null
}

export async function getTrendsData(): Promise<TrendsData | null> {
  const data = await readJson<TrendsData & { history_provenance?: string }>('trends.json')
  if (!data || data.history_provenance === 'observed_listing_v1') return data
  return { ...data, has_history: false, week_number: 1,
    hot_categories: data.hot_categories.map(({category,count})=>({category,count})),
    declining_categories: data.declining_categories.map(({category,avg_sentiment})=>({category,avg_sentiment})),
    price_movements: data.price_movements?.map(({category,avg_price})=>({category,avg_price})) }
}

export async function getNewTodayData(): Promise<NewTodayData> {
  return (await readJson<NewTodayData>('new_today.json')) ?? { date: '', total_products: 0, products: [] }
}

export function getFreshFindsData(): Promise<FreshFindsData | null> {
  return readJson<FreshFindsData>('fresh_finds.json')
}
