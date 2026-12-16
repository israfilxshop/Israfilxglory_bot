"""HTTP clients for FFGlory and Telegram Bot APIs."""
import requests
class APIError(Exception):
 def __init__(self,message,status=None,uncertain=False): super().__init__(message); self.message=message; self.status=status; self.uncertain=uncertain
class FFGlory:
 def __init__(self,base,api_key,master_key,timeout=25): self.base=base.rstrip('/'); self.api_key=api_key; self.master_key=master_key; self.timeout=timeout
 def call(self,method,path,payload=None,params=None,auth=True):
  headers={}; query=dict(params or {})
  if auth:
   if not self.api_key or not self.master_key: raise APIError('Main Server credentials are not configured')
   query['api_key']=self.api_key; headers['x-api-key']=self.master_key
  try: r=requests.request(method,self.base+path,params=query,headers=headers,json=payload,timeout=(8,self.timeout))
  except requests.Timeout: raise APIError('Main Server timed out. The result may be unknown; do not retry this action yet.',uncertain=True) from None
  except requests.RequestException: raise APIError('Main Server connection failed. The result may be unknown; do not retry this action yet.',uncertain=True) from None
  try: data=r.json()
  except ValueError: data={'error':f'Invalid server response (HTTP {r.status_code})'}
  if r.status_code>=400:
   msg=data.get('error',data.get('message','Request failed')) if isinstance(data,dict) else 'Request failed'; raise APIError(str(msg),r.status_code,bool(r.status_code>=500 and method.upper()=='POST'))
  return data
 def me(self): return self.call('GET','/api/auth/me')
 def pricing(self): return self.call('GET','/api/pricing',auth=False)
 def launch(self,region,clan_id): return self.call('POST','/api/client/auto-clan-group',{'region':region,'clan_id':clan_id})
 def my_groups(self): return self.call('GET','/api/client/my-groups')
 def action(self,action,group_id): return self.call('POST','/api/client/group-action',{'action':action,'group_id':group_id})
 def create_coupon(self,basic,premium): return self.call('POST','/api/client/create-coupon',{'basic_credits':basic,'premium_credits':premium})
 def my_coupons(self): return self.call('GET','/api/client/my-coupons')
 def redeemed_coupons(self): return self.call('GET','/api/client/redeemed-coupons')
 def redeem(self,code): return self.call('POST','/api/client/redeem-coupon',{'code':code})
 def cancel_coupon(self,code): return self.call('POST','/api/client/cancel-coupon',{'code':code})
 def transactions(self): return self.call('GET','/api/client/transactions')
 def cancel_transaction(self,transaction_id): return self.call('POST','/api/client/cancel-transaction',{'transaction_id':transaction_id})
 def group_history(self): return self.call('GET','/api/client/group-history')
 def glory_progression(self,group_id): return self.call('GET','/api/client/glory-progression',params={'group_id':group_id})
 def activity_log(self): return self.call('GET','/api/client/activity-log')
 def notifications(self): return self.call('GET','/api/client/notifications')
class TG:
 def __init__(self,token,base='https://api.telegram.org'): self.url=f'{base.rstrip("/")}/bot{token}/'
 def call(self,method,**data):
  try: r=requests.post(self.url+method,json=data,timeout=40); out=r.json()
  except (requests.RequestException,ValueError): raise RuntimeError('Telegram connection failed') from None
  if not out.get('ok'): raise RuntimeError(out.get('description','Telegram API error'))
  return out.get('result')
 def updates(self,offset): return self.call('getUpdates',offset=offset,timeout=30,allowed_updates=['message','callback_query'])
 def remove_keyboard(self,cid,text='Old menu removed. Use the inline buttons below.'):
  return self.call('sendMessage',chat_id=cid,text=text,reply_markup={'remove_keyboard':True})
 def send(self,cid,text,markup=None):
  a={'chat_id':cid,'text':text,'parse_mode':'HTML','disable_web_page_preview':True}
  if markup: a['reply_markup']=markup
  return self.call('sendMessage',**a)
 def edit(self,cid,mid,text,markup=None):
  a={'chat_id':cid,'message_id':mid,'text':text,'parse_mode':'HTML','disable_web_page_preview':True}
  if markup: a['reply_markup']=markup
  try: return self.call('editMessageText',**a)
  except RuntimeError as e:
   if 'message is not modified' not in str(e).lower(): raise
 def answer(self,qid,text=''):
  try: self.call('answerCallbackQuery',callback_query_id=qid,text=text)
  except RuntimeError: pass
