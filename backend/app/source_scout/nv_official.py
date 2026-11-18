import re,urllib.request,urllib.parse,http.cookiejar
from html.parser import HTMLParser
URL='https://app.nvcontractorsboard.com/Clients/nvscb/Public/ContractorListing/ListingSearch.aspx'
NAMES={'lbBusinessName':'company','lbCompoundStreet':'address','lbCityStateZip':'city_state_zip','lnkLicense':'license','lbPhone':'phone','lbClassifications':'trade','lbExpires':'expires','lbStatus':'status'}
class HiddenForm(HTMLParser):
 def __init__(self):super().__init__();self.values={}
 def handle_starttag(self,tag,attrs):
  d=dict(attrs)
  if tag=='input' and d.get('type')=='hidden' and d.get('name'):self.values[d['name']]=d.get('value','')
class Records(HTMLParser):
 def __init__(self):super().__init__();self.rows={};self.capture=None;self.parts=[]
 def handle_starttag(self,tag,attrs):
  d=dict(attrs);ident=d.get('id','')
  if tag in ('span','a'):
   m=re.fullmatch(r'ContentPlaceHolder1_dtgResults_(\w+)_(\d+)',ident)
   if m and m[1] in NAMES:self.capture=(int(m[2]),NAMES[m[1]],tag);self.parts=[]
  if tag=='br' and self.capture:self.parts.append('\n')
 def handle_data(self,t):
  if self.capture:self.parts.append(t)
 def handle_endtag(self,tag):
  if self.capture and self.capture[2]==tag:
   i,k,_=self.capture;self.rows.setdefault(i,{})[k]=''.join(self.parts).strip();self.capture=None
def parse(body):
 # Result HTML begins with a very large encoded VIEWSTATE. Record markup is after it.
 t=body.decode('utf-8-sig',errors='replace');
 if '</html>' not in t[-2000:].lower():raise ValueError('NV result HTML is truncated')
 a=t.find('id="ContentPlaceHolder1_dtgResults"')
 if a<0:raise ValueError('NV result table not present; do not treat a shell/challenge/truncated response as empty success')
 a=t.rfind('<table',0,a);p=Records();p.feed(t[a:]);records=[]
 for i,r in sorted(p.rows.items()):
  r['license']=re.sub(r'^License #:\s*','',r.get('license','')).strip()
  r['expires']=re.sub(r'^Expires:\s*','',r.get('expires','')).strip()
  r['trade']=re.sub(r'^Classifications:\s*','',r.get('trade','')).strip()
  c=re.fullmatch(r'(.+?)\s+([A-Z]{2})\s+(\d{5}(?:-\d{4})?)',r.get('city_state_zip',''))
  if c:r.update(city=c[1].strip(),mail_state=c[2],zip=c[3])
  records.append(r)
 return records
def fetch(county='0',classification='0',max_bytes=60000000):
 op=urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
 with op.open(urllib.request.Request(URL,headers={'User-Agent':'LeadHunterPro public-source verification/1.0'}),timeout=18) as q:body=q.read(500000)
 p=HiddenForm();p.feed(body.decode(errors='replace'));v=p.values
 v.update({'ctl00$ContentPlaceHolder1$County':county,'ctl00$ContentPlaceHolder1$App':classification,'__EVENTTARGET':'ctl00$ContentPlaceHolder1$btnSearch','__EVENTARGUMENT':''})
 with op.open(urllib.request.Request(URL,data=urllib.parse.urlencode(v).encode(),headers={'User-Agent':'LeadHunterPro public-source verification/1.0','Referer':URL}),timeout=45) as q:body=q.read(max_bytes+1);meta={'status':q.status,'final_url':q.url,'content_type':q.headers.get('Content-Type'),'bytes':len(body)}
 if len(body)>max_bytes:raise ValueError('NV response exceeded bounded body limit')
 return parse(body),meta,body
