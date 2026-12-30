"""Offline checks. Run python -m unittest discover -s phase1_scraping."""
import unittest
from unittest.mock import Mock, patch
from listing_guard import limited_listing, validated_rows
from structured_listings import fetch_listings, normalize
from run_deals_scrape import _parse_listing_html
from run_light_scrape import _parse_daily_html

ITEM = dict(id="PID1", title="Example product", url="https://www.flipkart.com/test/p/example?pid=PID1",
            image="https://rukminim1.flixcart.com/image/test.jpg", price=700, currency="INR",
            original_price=1000, discount_percent=30, rating=4.2, reviews_count=75, ratings_count=800)
CATEGORIES = {"Beauty": "https://www.flipkart.com/beauty/pr?sid=g9b,ffi"}
HTML = """<div data-id="row"><a href="/test/p/example?pid=PID1" title="name">Example product</a>
<div class="hZ3P6w">₹700</div><s>₹1,000</s><span>30% off</span>
<span class="Wphh3N">800 Ratings &amp; 75 Reviews</span>EMI ₹80</div>"""


class TestListings(unittest.TestCase):
    def test_two_parsers(self):
        self.assertEqual(_parse_daily_html(HTML,'Beauty')[0]['price'], 700)
        row = _parse_listing_html(HTML,'Beauty')[0]
        self.assertEqual((row['original_price'],row['review_count']), (1000,75))
        self.assertFalse(_parse_listing_html(HTML.replace('30%', '80%'), 'Beauty'))

    def test_validated_prices(self):
        row = normalize(ITEM,'Beauty',True)
        self.assertEqual((row['review_count'],row['discount_percent']), (75,30))
        for change in [dict(price=0),dict(price=960, discount_percent=4),dict(currency='USD'),
                       dict(discount_percent=65),dict(in_stock=False),dict(id='different'),
                       dict(url='https://invalid.example/p/test?pid=PID1')]:
            self.assertIsNone(normalize({**ITEM,**change},'Beauty',True))

    def test_duplicate_and_missing(self):
        row = normalize(ITEM,'Beauty',False)
        other = dict(row,flipkart_url=row['flipkart_url']+'&tracking=2',price=600)
        self.assertEqual(validated_rows([row,other], CATEGORIES, 1), [other])
        with self.assertRaises(RuntimeError):
            validated_rows([row,other], CATEGORIES, 2)
        with self.assertRaises(RuntimeError):
            validated_rows([], CATEGORIES, 1)

    @patch('requests.get')
    def test_cost(self, get):
        get.return_value = Mock(status_code=403,headers={})
        with self.assertRaises(RuntimeError):
            limited_listing('https://www.flipkart.com/', 'mock')
        self.assertEqual(get.call_count,1)
        self.assertEqual(get.call_args.kwargs['params']['max_cost'],5)

    @patch('requests.get')
    def test_page_limit_and_no_fallback(self, get):
        get.return_value = Mock(status_code=200)
        payload = dict(products=[ITEM],next_page=2,credits_used=1,cached=False,sid="g9b,ffi")
        get.return_value.json.return_value = payload
        self.assertEqual(len(fetch_listings('mock',CATEGORIES,False)),1)
        self.assertEqual(get.call_count,2)
        self.assertEqual(get.call_args.kwargs['params']['sort'],'recency_desc')
        self.assertEqual(get.call_args.kwargs['params']['url'],'https://www.flipkart.com/beauty-and-grooming/pr?sid=g9b,ffi')
        for change in [dict(cached=True),dict(credits_used=4),dict(products=None)]:
            get.return_value.json.return_value = {**payload,**change}
            with self.assertRaises(RuntimeError):
                fetch_listings('mock',CATEGORIES,True)
        get.return_value = Mock(status_code=401)
        with self.assertRaises(RuntimeError):
            fetch_listings('mock',CATEGORIES,True)
