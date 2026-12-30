"""Adapter checks from the December 30 live endpoint validation. Requests are mocked."""
import unittest
from unittest.mock import patch, Mock
from structured_listings import fetch_listings, normalize, CATEGORY_PATHS

def product(pid, **kw):
    return dict(id=pid, title="Example product", url=f"https://www.flipkart.com/example/p/itm{pid}?pid={pid}",
                image="https://rukminim1.flixcart.com/image/test.jpg", price=900, original_price=1500,
                discount_percent=40, currency="INR", in_stock=True, rating=4.2, reviews_count=10, **kw)

class TestAdapter(unittest.TestCase):
    def test_real_observed_record(self):
        item=dict(id="MOBHQV9YCUG4ZQZK", title="Apple iPhone 17 (Black, 256 GB)", 
                  url="https://www.flipkart.com/apple-iphone-17-black-256-gb/p/itmc61b40459dd98?pid=MOBHQV9YCUG4ZQZK",
                  image="https://rukminim1.flixcart.com/image/832/832/xif0q/mobile/2/p/o/-original-imahqvad9pbyujab.jpeg?q=70",
                  currency="INR", in_stock=True, price=89100, original_price=99900, discount_percent=10,
                  rating=4.6, reviews_count=3714)
        row=normalize(item,"Electronics",False)
        self.assertEqual((row["price"],row["rating"],row["review_count"]),(89100,4.6,3714))
    def test_no_reviews_are_not_invented(self):
        row=normalize({**product("a"),"rating":0,"reviews_count":0},"Fashion",False)
        self.assertIsNone(row["rating"])
        self.assertEqual(row["review_count"],0)
    def test_weekly_bounds(self):
        self.assertIsNone(normalize(product("a"),"Laptops",True))
        self.assertIsNone(normalize({**product("b"),"price":90,"original_price":1500,"discount_percent":94},"Beauty",True))
        self.assertIsNotNone(normalize(product("c"),"Beauty",True))
    @patch("structured_listings.requests.get")
    def test_verified_category_path(self,get):
        get.return_value=Mock(status_code=200)
        get.return_value.json.return_value=dict(products=[product(str(i)) for i in range(12)], sid="clo",cached=False,credits_used=1,next_page=2)
        rows=fetch_listings("mock",{"Fashion":"https://www.flipkart.com/clothing/pr?sid=clo"},False)
        self.assertEqual(len(rows),10)
        self.assertEqual(get.call_args.kwargs["params"]["url"],"https://www.flipkart.com/clothing-and-accessories/pr?sid=clo")
        self.assertEqual(get.call_args.kwargs["params"]["raw"],"0")
        self.assertEqual(get.call_count,1)
    @patch("structured_listings.requests.get")
    def test_womens_search(self,get):
        get.return_value=Mock(status_code=200)
        get.return_value.json.return_value=dict(products=[product(str(i)) for i in range(12)],cached=False,credits_used=1)
        rows=fetch_listings("mock",{"Women_Fashion":"https://www.flipkart.com/womens-clothing/pr?sid=clo,rvz"},True)
        self.assertEqual(len(rows),12)
        self.assertTrue(get.call_args.args[0].endswith("/search"))
        self.assertEqual(get.call_args.kwargs["params"]["q"],"women kurta saree dress ethnic wear")
    @patch("structured_listings.requests.get")
    def test_cross_category_duplicate(self,get):
        def response(url, **kw):
            sid=kw["params"]["url"].split("sid=")[1]
            out=[product(str(i)) for i in range(10)] if sid=="clo" else [product(str(i)) for i in range(9,20)]
            r=Mock(status_code=200);r.json.return_value=dict(products=out,sid=sid,cached=False,credits_used=1)
            return r
        get.side_effect=response
        rows=fetch_listings("mock",{"Fashion":"https://www.flipkart.com/clothing/pr?sid=clo","Beauty":"https://www.flipkart.com/beauty/pr?sid=g9b,ffi"},False)
        self.assertEqual(len(rows),20)
        self.assertEqual(len({x["flipkart_url"] for x in rows}),20)
    @patch("structured_listings.requests.get")
    def test_cost_and_fail_closed(self,get):
        response=Mock(status_code=200)
        get.return_value=response
        for payload in [dict(products=[],sid="clo",cached=True,credits_used=1),dict(products=[],sid="clo",cached=False,credits_used=2),dict(products=[],sid="wrong",cached=False,credits_used=1)]:
            response.json.return_value=payload
            with self.assertRaises(RuntimeError):
                fetch_listings("mock",{"Fashion":"https://www.flipkart.com/clothing/pr?sid=clo"},False)
        response.status_code=402
        with self.assertRaises(RuntimeError):
            fetch_listings("mock",{"Fashion":"https://www.flipkart.com/clothing/pr?sid=clo"},False)
if __name__=="__main__":unittest.main()
