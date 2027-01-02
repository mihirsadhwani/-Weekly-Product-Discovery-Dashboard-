import sys, os, re, json, types, unittest, contextlib, io, tempfile
from pathlib import Path
from unittest.mock import Mock, patch
from collections import Counter
try:
    import requests
except ImportError:
    from pip._vendor import requests
    sys.modules['requests']=requests
try:
    import bs4
except ImportError:
    bs4=types.ModuleType('bs4')
    bs4.BeautifulSoup=Mock(side_effect=AssertionError('legacy parser must not run'))
    sys.modules['bs4']=bs4
sys.path[:0]=[str(Path.cwd()/p) for p in ('phase1_scraping','phase2_analysis','phase3_final_output')]
import run_light_scrape as daily
import run_deals_scrape as weekly
import quick_analyzer as qa
from enrich_metrics import backfill_rating_and_reviews
from structured_listings import fetch_listings
from test_apish_adapter import TestAdapter, product
OUT=None
def read(name): return json.loads((OUT/name).read_text())
def fake_get(url, **kw):
    assert url.startswith('https://api.api.sh/flipkart/v1/'), url
    p=kw['params']
    if url.endswith('/reviews'):
        r=Mock(status_code=200)
        r.json.return_value=dict(product_id=p['id'],credits_used=1,cached=False,reviews=[{'text':'Synthetic review one'},{'text':'Synthetic review two'}])
        return r
    sid=p.get('url','').split('sid=')[-1] or None; query=p.get('q')
    segment=(sid or query).replace(',','').replace(' ','')
    rows=[]
    for i in range(20):
        pid=f'{segment}-{i}'
        rows.append({**product(pid), 'title':f'{segment} product {i}', 'price':20000+i*100,
          'original_price':(20000+i*100)*2, 'discount_percent':50, 'rating':4.2})
    r=Mock(status_code=200)
    r.json.return_value=dict(products=rows,sid=sid,cached=False,credits_used=1)
    return r
def fake_post(url, **kw):
    assert url.startswith('https://generativelanguage.googleapis.com/')
    prompt=kw['json']['contents'][0]['parts'][0]['text']
    n=int(re.search(r'each of the (\d+)',prompt)[1])
    r=Mock(status_code=200)
    r.json.return_value={'candidates':[{'content':{'parts':[{'text':json.dumps([
      dict(idx=i,quick_score=84,top_pros=['Test benefit','Test fit'],top_con='Test concern',quick_verdict='Worth checking') for i in range(n)])}]}}]}
    return r
class Integration(unittest.TestCase):
    def setUp(self):
        global OUT
        self.stack=contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        root=Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        OUT=root/'output'
        OUT.mkdir()
        for module in (daily, weekly):
            self.stack.enter_context(patch.object(module,'__file__',str(root/'phase1_scraping'/Path(module.__file__).name)))
        for p in [patch.dict(os.environ,{'APISH_KEY':'mock','GEMINI_API_KEY':'mock'}),patch('requests.get',side_effect=fake_get),patch('requests.post',side_effect=fake_post),patch('time.sleep'),patch.object(daily,'sync_playwright'),patch.object(weekly,'sync_playwright'),patch.object(daily,'_scrape_reviews',return_value=['Synthetic review one','Synthetic review two']),patch.object(weekly,'_scrape_reviews',return_value=(['Synthetic review one','Synthetic review two'],None,None)),patch.object(daily,'_legacy_listings',side_effect=AssertionError('legacy source')),patch.object(weekly,'_legacy_listings',side_effect=AssertionError('legacy source'))]:
            self.stack.enter_context(p)
        self.stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
    def test_daily_output(self):
        rows=daily.scrape_light(); data=read('fresh_finds.json')
        self.assertEqual(len(rows),40); self.assertEqual(data['total_products'],40)
        self.assertEqual(set(Counter(p['category'] for p in rows).values()),{10})
        self.assertEqual(sum(p['quick_analysis']['quick_score']==84 for p in rows),12)
        self.assertEqual(requests.get.call_count,16)
        daily.scrape_light(); self.assertEqual(read('fresh_finds.json')['total_products'],40)
        self.assertEqual(requests.get.call_count,32)
        self.assertEqual(requests.post.call_count,4) # 12 newly reviewed per run, batched twice
    def test_weekly_output(self):
        rows=weekly.scrape_deals(); data=read('products.json')
        self.assertEqual(len(rows),80); self.assertEqual(data['total_products'],80)
        self.assertEqual(set(Counter(p['category'] for p in rows).values()),{10})
        self.assertEqual(sum(p['analysis']['quality_score']>0 for p in rows),72)
        self.assertTrue(all(len(p['comparisons'])==2 and 'vfm_score' in p for p in rows))
        self.assertEqual(requests.get.call_count,80)
        self.assertTrue(all(p['price_prediction'] is None and len(p['price_history'])==1 for p in rows))
        self.assertEqual(read('deals_finds.json')['total_products'],160)
        self.assertTrue(read('trends.json'))
    def test_daily_failed_source_keeps_snapshot(self):
        daily.scrape_light(); before=(OUT/'fresh_finds.json').read_bytes()
        with patch('requests.get',return_value=Mock(status_code=402)):
            with self.assertRaises(RuntimeError): daily.scrape_light()
        self.assertEqual((OUT/'fresh_finds.json').read_bytes(),before)
    def test_weekly_failed_category_keeps_snapshot(self):
        weekly.scrape_deals(); before=(OUT/'products.json').read_bytes()
        def missing(url, **kw):
            r=fake_get(url,**kw)
            if 'sid=g9b,ffi' in kw['params'].get('url',''):
                r.json.return_value['products']=[]
            return r
        with patch('requests.get',side_effect=missing):
            with self.assertRaises(RuntimeError): weekly.scrape_deals()
        self.assertEqual((OUT/'products.json').read_bytes(),before)
    def test_observed_price_history(self):
        p=dict(data_provenance='observed_listing_v1',price=800,scraped_at='2026-12-30T00:00:00Z')
        old=dict(data_provenance='observed_listing_v1',price=1000,scraped_at='2026-12-23T00:00:00Z')
        backfill_rating_and_reviews(p,old)
        self.assertEqual(p['price_change_pct'],-20); self.assertEqual(len(p['price_history']),2)
        backfill_rating_and_reviews(p,{**old,'data_provenance':'legacy'})
        self.assertNotIn('previous_price',p); self.assertEqual(len(p['price_history']),1)
    def test_guard_missing_review(self):
        # Missing reviews must never trigger a fabricated review-based AI score.
        p={'name':'No reviews','category':'Beauty','price':999,'review_count':0,'_reviews':[]}
        result,_,sent=qa.analyze_products([p],{})
        self.assertEqual(sent,0);self.assertEqual(result[0]['quick_score'],0)
        self.assertEqual(result[0]['analysis_basis'],'insufficient_reviews')
    def test_persistent_cache_across_days(self):
        daily.scrape_light()
        cache_file = OUT/'review_cache.json'
        cache = qa.load_cached_analyses(cache_file)
        self.assertEqual(len(cache),12)
        (OUT/'fresh_finds.json').unlink()
        daily.scrape_light()
        self.assertEqual(len(qa.load_cached_analyses(cache_file)),24)
        self.assertGreaterEqual(sum(p['quick_analysis']['quick_score'] == 84 for p in read('fresh_finds.json')['products']),24)
        self.assertEqual(requests.get.call_count,32)

    def test_price_observation_store_survives_missing_week(self):
        from observation_store import load_observations, save_observations
        from listing_guard import product_id
        from datetime import date, timedelta
        old=(date.today()-timedelta(days=14)).isoformat()
        now=date.today().isoformat()
        p=dict(product_id='P',flipkart_url='https://www.flipkart.com/p/itm?pid=P',
               data_provenance='observed_listing_v1',price=1000,scraped_at=old,
               price_history=[{'week':old,'price':1000}])
        save_observations(OUT,{},[p],product_id)
        prior=load_observations(OUT,product_id)
        self.assertEqual(prior[product_id(p)]['price'],1000)
        save_observations(OUT,prior,[],product_id)
        new={**p,'price':800,'scraped_at':now}
        backfill_rating_and_reviews(new,load_observations(OUT,product_id)[product_id(p)])
        self.assertEqual(new['price_change_pct'],-20)
        self.assertEqual(len(new['price_history']),2)
        save_observations(OUT,prior,[new],product_id)
        self.assertEqual(load_observations(OUT,product_id)[product_id(p)]['price'],800)
        # Unverified historical stock must not become trusted price evidence.
        legacy={**p,'flipkart_url':'https://www.flipkart.com/p/itm?pid=LEGACY','data_provenance':'legacy'}
        save_observations(OUT,{},[legacy],product_id)
        self.assertEqual(load_observations(OUT,product_id),{})

    def test_review_cache_minor_growth(self):
        from datetime import datetime, timezone
        p={'product_id':'MATURE','review_count':100}
        sample={'analysis_basis':'customer_reviews','quick_score':80,
                'review_count_at_analysis':100,'review_analyzed_at':datetime.now(timezone.utc).isoformat()}
        self.assertIsNotNone(qa.cached_review_analysis({**p,'review_count':105},{'MATURE':sample}))
        self.assertIsNone(qa.cached_review_analysis({**p,'review_count':106},{'MATURE':sample}))
        self.assertIsNone(qa.cached_review_analysis({**p,'review_count':99},{'MATURE':sample}))
        result,hits,sent=qa.analyze_products([{**p,'review_count':103}],{'MATURE':sample})
        self.assertEqual((hits,sent),(1,0))
        self.assertTrue(result[0]['analysis_reused'])
        self.assertEqual(result[0]['review_count_at_analysis'],100)

    def test_price_prediction_evidence_gate_and_direction(self):
        from price_forecast import forecast_price_drop
        p={'data_provenance':'observed_listing_v1','price':810,'scraped_at':'2026-12-28T00:00:00Z',
           'price_history':[{'week':'2026-12-14','price':1000},{'week':'2026-12-21','price':900},{'week':'2026-12-28','price':810}]}
        pred=forecast_price_drop(p)
        self.assertTrue(pred['likely'])
        self.assertEqual(pred['estimated_drop_pct'],'10.0%')
        self.assertFalse(pred['calibrated'])
        for bad in [{'data_provenance':'legacy'},{'from_backup':True},{'price_history':p['price_history'][-2:]},
                    {'price_history':[{'week':'2026-11-30','price':1000},*p['price_history'][1:]]},{'price':800}]:
            self.assertIsNone(forecast_price_drop({**p,**bad}))
        flat={**p,'price':1000,'price_history':[{'week':x['week'],'price':1000} for x in p['price_history']]}
        self.assertFalse(forecast_price_drop(flat)['likely'])

    def test_gemini_outputs_aligned_by_identity(self):
        response=Mock(status_code=200)
        response.json.return_value={'candidates':[{'content':{'parts':[{'text':json.dumps([
            dict(idx=1,quick_score=90),dict(idx=0,quick_score=40)])}]}}]}
        with patch('requests.post',return_value=response):
            rows=qa._gemini_batch([('first',['one','two']),('second',['one','two'])])
        self.assertEqual([r['quick_score'] for r in rows],[40,90])

    def test_credit_budget(self):
        from review_budget import Budget, DAILY_CAP, WEEKLY_CAP
        self.assertEqual(31*DAILY_CAP+5*WEEKLY_CAP,896)
        b=Budget()
        for i in range(16):
            b.get('reviews','test',{'id':'test'})
        self.assertEqual(b.remaining,0)
        with self.assertRaises(RuntimeError): b.get('reviews','test',{'id':'test'})
        self.assertEqual(requests.get.call_count,16)
    def test_review_validation(self):
        from review_budget import extract_reviews
        payload={'product_id':'X','credits_used':1,'cached':False,'reviews':[{'text':'Actual buyer review'},{'text':'Actual buyer review'},{'text':' '},{'author':'Do not retain'}]}
        self.assertEqual(extract_reviews(payload,'X'),['Actual buyer review'])
        for bad in [{'product_id':'wrong'},{'credits_used':2},{'cached':True},{'reviews':None}]:
            with self.assertRaises(ValueError): extract_reviews({**payload,**bad},'X')
    def test_review_cache_identity_and_invalidation(self):
        p={'name':'Fixture','flipkart_url':'https://www.flipkart.com/p/itm?pid=A','review_count':2,'_reviews':['Sample one','Sample two']}
        result,_,_=qa.analyze_products([p],{})
        p['quick_analysis']=result[0]
        (OUT/'fresh_finds.json').write_text(json.dumps({'products':[p]}))
        cache=qa.load_cached_analyses(OUT/'fresh_finds.json')
        self.assertTrue(qa.cached_review_analysis({**p,'flipkart_url':p['flipkart_url']+'&tracking=foo'},cache))
        self.assertIsNone(qa.cached_review_analysis({**p,'review_count':3},cache))
        self.assertIsNone(qa.cached_review_analysis(p,{'A':{**result[0],'review_analyzed_at':'2020-01-01T00:00:00+00:00'}}))
if __name__=='__main__': unittest.main(verbosity=2)
