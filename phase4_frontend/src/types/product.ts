export interface ProductAnalysis {
  pros: string[]
  cons: string[]
  top_quote: string
  sentiment_score: number
  recommendation: 'Buy' | 'Wait' | 'Skip'
  quality_score: number
}

export interface PricePrediction {
  likely: boolean
  confidence: 'high' | 'medium' | 'low'
  estimated_drop_pct: string
  timeframe: string
  method?: 'observed_momentum_v1'
  observation_count?: number
  as_of?: string
  calibrated?: boolean
}

export interface PriceHistoryPoint {
  week: string
  price: number
  mrp?: number
}

export interface ProductComparison {
  better_at: string[]
  weaker_at: string[]
  verdict: string
  compared_to: { name: string; price: number | null }
}

export interface TrendCategory {
  category: string
  count: number
  last_count?: number
  growth_pct?: number
}

export interface DecliningCategory {
  category: string
  avg_sentiment: number
  last_sentiment?: number
  drop_points?: number
}

export interface PriceMovement {
  category: string
  avg_price: number
  last_avg_price?: number
  delta?: number
}

export interface BestDeal {
  name: string
  price: number | null
  original_price?: number | null
  discount_percent?: number | null
  category: string
  score: number
  flipkart_url: string
}

export interface TrendsData {
  hot_categories: TrendCategory[]
  declining_categories: DecliningCategory[]
  emerging_keywords: { keyword: string; mentions: number }[]
  price_movements?: PriceMovement[]
  best_deal?: BestDeal | null
  has_history: boolean
  week_number: number
  generated_at: string
}

export interface Product {
  id: string
  name: string
  price: number | null
  original_price?: number | null
  previous_price?: number | null
  price_change?: number | null
  price_change_pct?: number | null
  lowest_price_6w?: number | null
  highest_price_6w?: number | null
  price_history?: PriceHistoryPoint[]
  discount_percent?: number | null
  image_url: string | null
  category: string
  sub_category: string | null
  rating: number | null
  review_count: number | null
  flipkart_url: string
  scraped_at: string | null
  analysis: ProductAnalysis
  quick_analysis?: QuickAnalysis | null
  ratings_count?: number | null
  is_vfm?: boolean
  vfm_score?: number
  price_prediction?: PricePrediction | null
  comparisons?: ProductComparison[]
}

export interface ProductsData {
  last_updated: string | null
  total_products: number
  products: Product[]
}

export interface NewTodayProduct {
  name: string
  price: number | null
  category: string
  image_url: string | null
  flipkart_url: string
  scraped_at: string | null
}

export interface NewTodayData {
  date: string
  total_products: number
  products: NewTodayProduct[]
}

export interface QuickAnalysis {
  quick_score: number
  top_pros: string[]
  top_con: string | null
  quick_verdict: 'Worth checking' | 'Wait for more data'
  analysis_basis?: 'customer_reviews' | 'insufficient_reviews' | 'analysis_unavailable'
  review_sample_size?: number
  review_analyzed_at?: string
  analysis_reused?: boolean
}

export interface FreshFind {
  name: string
  price: number | null
  category: string
  image_url: string | null
  flipkart_url: string
  scraped_at: string | null
  quick_analysis: QuickAnalysis | null
  rating?: number | null
  ratings_count?: number | null
  review_count?: number | null
}

export interface FreshFindsData {
  date: string
  total_products: number
  products: FreshFind[]
}

export const SORT_OPTIONS = [
  { value: 'quality_score', label: 'Top Rated'    },
  { value: 'reviews',       label: 'Most Reviews' },
  { value: 'price_asc',     label: 'Price: Low to High' },
  { value: 'price_desc',    label: 'Price: High to Low' },
]
