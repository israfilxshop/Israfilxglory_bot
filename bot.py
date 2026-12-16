"""ISRAFILXGLORY - shared Main Server account, isolated Telegram credit ledgers."""
import html, json, time, os, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import config
from clients import TG, FFGlory, APIError
from db import DB
from keyboards import kb, home, back, admin, page_nav
if not config.BOT_TOKEN: raise SystemExit('Missing BOT_TOKEN environment variable')
if not config.OWNER_ID: raise SystemExit('Missing OWNER_ID environment variable')
tg=TG(config.BOT_TOKEN); db=DB(config.DB_PATH); ff=FFGlory(config.FFG_BASE,config.FFG_API_KEY,config.FFG_MASTER_KEY); OWNER=config.OWNER_ID

def esc(v): return html.escape(str(v if v is not None else '-'))
def owner(uid): return int(uid)==OWNER
def send(cid,text,markup=None):
 try: tg.send(cid,text,markup)
 except Exception as e: print('Telegram send error:',repr(e))
def edit(cid,mid,text,markup=None):
 try: tg.edit(cid,mid,text,markup)
 except Exception: send(cid,text,markup)
def fmt(data): return '<pre>'+esc(json.dumps(data,ensure_ascii=False,indent=2)[:650])+'</pre>'
def show_home(cid,mid=None):
 text='<b>ISRAFILXGLORY</b>\nWelcome! Select an option.'
 edit(cid,mid,text,home()) if mid else send(cid,text,home())
def api_error(cid,e):
 if e.uncertain: send(cid,'<b>Result not confirmed</b>\n'+esc(e.message)+'\nPlease contact the owner before trying again.',back())
 else: send(cid,'<b>Main Server Error</b>\n'+esc(e.message),back())
def render_page(uid,cid,mid,title,payload,index=0,back_target='home'):
 raw=json.dumps(payload,ensure_ascii=False,indent=2,default=str)
 size=650
 pages=[raw[i:i+size] for i in range(0,len(raw),size)] or ['No data returned.']
 index=max(0,min(index,len(pages)-1))
 db.set_state(uid,'display_page',{'title':title,'pages':pages,'index':index,'back':back_target})
 body=f'<b>{esc(title)}</b>\n<pre>{esc(pages[index])}</pre>\nPage {index+1}/{len(pages)}'
 markup=page_nav(index,len(pages),back_target)
 if mid: edit(cid,mid,body,markup)
 else: send(cid,body,markup)

def api_view(uid,cid,fn,title,mid=None,back_target='home'):
 try: render_page(uid,cid,mid,title,fn(),0,back_target)
 except APIError as e: api_error(cid,e)
 except Exception as e: print('view error:',repr(e)); send(cid,'Unable to complete this request.',back())

def render_button_page(uid,cid,mid,title,items,index=0,back_target='home'):
 page_size=6
 pages=[items[i:i+page_size] for i in range(0,len(items),page_size)] or [[]]
 index=max(0,min(index,len(pages)-1))
 db.set_state(uid,'button_page',{'title':title,'pages':pages,'index':index,'back':back_target})
 rows=[[(label,data)] for label,data in pages[index]]
 nav=[]
 if index>0: nav.append(('⬅ Previous','page:prev'))
 if index+1<len(pages): nav.append(('Next ➡','page:next'))
 if nav: rows.append(nav)
 rows.append([('⬅ Back',back_target),('🏠 Main Menu','home')])
 text=f'<b>{esc(title)}</b>\nPage {index+1}/{len(pages)}\nSelect an item.'
 markup=kb(rows)
 if mid: edit(cid,mid,text,markup)
 else: send(cid,text,markup)
def account(cid,uid):
 server=None
 if owner(uid):
  try: server=ff.me()
  except APIError as e: print('Main Server account lookup:',e.message)
 b,p=db.balance(uid); u=db.user(uid)
 lines=['<b>My Account</b>',f'Telegram ID: <code>{uid}</code>',f"Name: {esc((u['first_name'] or '')+' '+(u['last_name'] or ''))}",f"Username: @{esc(u['username'] or 'not set')}",f"Joined: {time.strftime('%Y-%m-%d',time.localtime(u['joined_at'])) if u and u['joined_at'] else '-'}",f'<b>My Bot Credits</b>\nBasic: {b}\nPremium: {p}']
 if owner(uid) and server: lines += ['', '<b>Shared Main Server Account</b>',f"Username: {esc(server.get('username'))}",f"Server basic: {esc(server.get('basic_credits'))}",f"Server premium: {esc(server.get('premium_credits'))}"]
 send(cid,'\n'.join(lines),back())
def ask(uid,cid,step,prompt,data=None): db.set_state(uid,step,data or {}); send(cid,prompt,back())

def admin_markup(uid):
 if owner(uid): return admin()
 role,perms=db.role(uid); perms=set(perms)
 rows=[]
 if 'users' in perms: rows.append([('Users','adm:users')])
 if 'credit' in perms: rows.append([('Credit Adjustment','adm:credit')])
 if 'broadcast' in perms: rows.append([('Broadcast','adm:broadcast')])
 if 'settings' in perms: rows.append([('Settings','adm:settings')])
 if 'cancel_tx' in perms: rows.append([('Cancel Transaction','adm:cancel_tx')])
 if 'uncertain' in perms: rows.append([('Uncertain Operations','adm:uncertain')])
 rows.append([('⬅ Main Menu','home')])
 return kb(rows)
def uncertain(op,cid,action):
 db.finish(op,'uncertain',action+' outcome unknown')
 send(cid,'<b>Pending verification</b>\nMain Server did not confirm the result. Your local balance is held safely; do not repeat this action. Contact the owner for reconciliation.',back())

def callback(uid,cid,mid,data):
 private_only={'account','coupon:new','coupon:redeem','coupon:cancel','coupons','redeemed','transactions','activity','launch','glory'}
 if cid!=uid and data in private_only:
  send(cid,'For privacy and security, open the bot in a private chat to use this feature.')
  return
 if data=='home':
  step,stdata=db.state(uid)
  if step=='launch_clan' and stdata.get('op'): db.rollback_operation(stdata['op'],'User cancelled before sending Clan ID')
  db.clear_state(uid); show_home(cid,mid); return
 if data=='account': account(cid,uid); return
 if data.startswith('page:'):
  state=db.state(uid)
  if not state or state[0] not in ('display_page','button_page'):
   send(cid,'This page has expired.',home()); return
  view=state[1]; pages=view.get('pages',[]); index=int(view.get('index',0))
  index=max(0,min(index+(1 if data=='page:next' else -1),len(pages)-1))
  if state[0]=='button_page':
   db.set_state(uid,'button_page',{'title':view.get('title','Menu'),'pages':pages,'index':index,'back':view.get('back','home')})
   rows=[[(label,target)] for label,target in pages[index]]; nav=[]
   if index>0: nav.append(('⬅ Previous','page:prev'))
   if index+1<len(pages): nav.append(('Next ➡','page:next'))
   if nav: rows.append(nav)
   rows.append([('⬅ Back',view.get('back','home')),('🏠 Main Menu','home')])
   edit(cid,mid,f'<b>{esc(view.get("title","Menu"))}</b>\nPage {index+1}/{len(pages)}\nSelect an item.',kb(rows)); return
  db.set_state(uid,'display_page',{'title':view.get('title','Details'),'pages':pages,'index':index,'back':view.get('back','home')})
  body=f'<b>{esc(view.get("title","Details"))}</b>\n<pre>{esc(pages[index])}</pre>\nPage {index+1}/{len(pages)}'
  edit(cid,mid,body,page_nav(index,len(pages),view.get('back','home'))); return
 if data=='pricing': api_view(uid,cid,ff.pricing,'Pricing & Regions',mid); return
 if data=='launch':
  if cid!=uid: send(cid,'Please open the bot privately to launch a group.'); return
  try:
   pricing=ff.pricing(); items=[(f"{r.get('region_name',r.get('id'))} ({r.get('tier','')})",'region:'+str(r.get('id'))) for r in pricing.get('regions',[]) if r.get('enabled',True)]
   render_button_page(uid,cid,mid,'Select Region',items,0,'home')
  except APIError as e: api_error(cid,e)
  return
 if data.startswith('region:'):
  region=data.split(':',1)[1]
  try: pricing=ff.pricing(); r=next(x for x in pricing.get('regions',[]) if str(x.get('id'))==region)
  except Exception: send(cid,'Region details unavailable.',back()); return
  tier=str(r.get('tier','')).lower()
  if tier not in ('basic','premium'): send(cid,'This region credit tier is not recognized. Ask the owner to verify pricing.',back()); return
  try: op=db.reserve(uid,'launch',1 if tier=='basic' else 0,1 if tier=='premium' else 0,'region='+region)
  except ValueError: send(cid,'Insufficient bot credits for this region.',back()); return
  ask(uid,cid,'launch_clan','Send the <b>Clan ID</b>.',{'region':region,'op':op}); return
 if data=='groups':
  try: server_data=ff.my_groups()
  except APIError as e: api_error(cid,e); return
  if owner(uid):
   server_rows=server_data.get('groups',server_data.get('data',[])) if isinstance(server_data,dict) else server_data
   items=[]
   if isinstance(server_rows,list):
    for g in server_rows:
     if isinstance(g,dict):
      gid=g.get('group_id',g.get('id'))
      if gid is not None: items.append((str(g.get('clan_id',gid))+' · '+str(gid),'group:'+str(gid)))
   if not items:
    local=db.groups_for(uid); items=[(str(r['group_id']),'group:'+str(r['group_id'])) for r in local]
  else:
   rows=db.groups_for(uid); items=[(str(r['group_id'])[:22],'group:'+str(r['group_id'])) for r in rows]
  if not items: send(cid,'<b>My Groups</b>\nNo groups are linked to your Telegram account yet.',back()); return
  render_button_page(uid,cid,mid,'My Groups',items,0,'home'); return
 if data=='coupons':
  if owner(uid): api_view(uid,cid,ff.my_coupons,'Shared Main Server Coupons',mid)
  else: api_view(uid,cid,lambda:[dict(x) for x in db.coupons_for(uid)],'My Coupons',mid)
  return
 if data=='redeemed':
  if owner(uid): api_view(uid,cid,ff.redeemed_coupons,'Shared Main Server Redeemed Coupons',mid)
  else: api_view(uid,cid,lambda:[dict(x) for x in db.coupons_for(uid) if x['kind']=='redeemed'],'My Redeemed Coupons',mid)
  return
 if data=='transactions':
  if owner(uid): api_view(uid,cid,ff.transactions,'Main Server Transactions',mid)
  else: api_view(uid,cid,lambda:[dict(x) for x in db.ledger(uid,50)],'My Transactions',mid)
  return
 if data=='glory': ask(uid,cid,'glory_group','Send your Group ID to view Glory Progression.'); return
 if data=='coupon:cancel': ask(uid,cid,'coupon_cancel','Send the code of a coupon you generated from this bot.'); return
 if data=='transaction:cancel':
  if not owner(uid): send(cid,'Only the owner can cancel a shared Main Server transaction.',back()); return
  ask(uid,cid,'transaction_cancel','Send the Main Server Transaction ID to cancel.'); return
 if data=='coupon:new':
  if cid!=uid: send(cid,'Please open the bot privately to generate a coupon.'); return
  ask(uid,cid,'coupon_basic','Enter Basic credits for the coupon (1–100).'); return
 if data=='coupon:redeem':
  if cid!=uid: send(cid,'Please open the bot privately to redeem a coupon.'); return
  ask(uid,cid,'coupon_redeem','Send the coupon code you received.'); return
 if data=='history':
  if owner(uid): api_view(uid,cid,ff.group_history,'Shared Main Server Group History',mid)
  else: send(cid,'Group history is available only to the owner because the Main Server account is shared.',back())
  return
 if data=='activity':
  if owner(uid): api_view(uid,cid,ff.activity_log,'Shared Main Server Activity Log',mid)
  else: api_view(uid,cid,lambda:[dict(x) for x in db.ledger(uid,50)],'My Activity Log',mid)
  return
 if data=='notifications':
  if owner(uid): api_view(uid,cid,ff.notifications,'Shared Main Server Notifications',mid)
  else: send(cid,'Notifications are managed by the owner.',back())
  return
 if data.startswith('group:'):
  gid=data.split(':',1)[1]
  if not db.owns_group(uid,gid) and not owner(uid): send(cid,'You do not own this group in the bot.',back('groups')); return
  edit(cid,mid,'<b>Group</b>\n<code>'+esc(gid)+'</code>',kb([[('Get Glory','gact:get-glory:'+gid),('Clan Info','gact:get-clan-info:'+gid)],[('Restart','gact:restart:'+gid),('Stop','gact:stop:'+gid)],[('Delete','gact:delete:'+gid)],[('⬅ Back','groups')]])); return
 if data.startswith('gact:'):
  _,act,gid=data.split(':',2)
  if not db.owns_group(uid,gid) and not owner(uid): send(cid,'You do not own this group in the bot.',back('groups')); return
  try:
   result=ff.action(act,gid)
   if act=='delete':
    if owner(uid): db.run('DELETE FROM user_groups WHERE group_id=?',(gid,))
    else: db.remove_group(uid,gid)
   send(cid,'<b>'+esc(act)+'</b>\n'+fmt(result),back('groups'))
  except APIError as e: api_error(cid,e)
  return
 if data=='support':
  link=db.setting('support_wa',config.SUPPORT_WA); send(cid,('<a href="'+esc(link)+'">WhatsApp Support</a>' if link else 'WhatsApp support is not configured.'),back()); return
 if data=='social':
  links=[]; yt=db.setting('youtube',config.YOUTUBE_URL); fb=db.setting('facebook',config.FACEBOOK_URL)
  if yt: links.append('<a href="'+esc(yt)+'">YouTube</a>')
  if fb: links.append('<a href="'+esc(fb)+'">Facebook</a>')
  send(cid,' | '.join(links) if links else 'Social links are not configured.',back()); return
 if data=='admin':
  if owner(uid) or db.allowed(uid,'panel',OWNER): edit(cid,mid,'<b>Admin Panel</b>',admin_markup(uid))
  else: send(cid,'You do not have Admin Panel permission.',back())
  return
 if data.startswith('adm:'):
  act=data.split(':',1)[1]
  permission=('users' if act=='users' or act.startswith('user:') else
              'credit' if act=='credit' else
              'roles' if act=='roles' else
              'broadcast' if act=='broadcast' else
              'settings' if act=='settings' else
              'cancel_tx' if act=='cancel_tx' else
              'uncertain' if act=='uncertain' or act.startswith('op:') else
              'ban' if act.startswith('ban:') or act.startswith('unban:') else None)
  if not owner(uid) and (not permission or not db.allowed(uid,permission,OWNER)):
   send(cid,'You do not have permission for this action.',back('admin')); return
  if act=='roles' and not owner(uid): send(cid,'Only the owner can grant or change roles.',back('admin')); return
  if act=='users':
   users=db.all('SELECT tg_id,username,first_name FROM users ORDER BY joined_at DESC')
   items=[(f"{r['first_name'] or r['username'] or r['tg_id']} · {r['tg_id']}",f"adm:user:{r['tg_id']}") for r in users]
   render_button_page(uid,cid,mid,'Users',items,0,'admin'); return
  if act=='credit': ask(uid,cid,'credit_user','Send user Telegram ID.'); return
  if act=='roles': ask(uid,cid,'role_user','Send Telegram ID to set role.'); return
  if act=='broadcast': ask(uid,cid,'broadcast','Send the broadcast message.'); return
  if act=='settings': send(cid,'Use /set support_wa URL, /set youtube URL, or /set facebook URL.',back('admin')); return
  if act=='cancel_tx': ask(uid,cid,'transaction_cancel','Send the Main Server Transaction ID to cancel.'); return
  if act=='uncertain':
   items=[('User '+str(x['tg_id'])+' · '+x['kind']+' · '+x['op_id'][:7],'adm:op:'+x['op_id']) for x in db.operations_pending()]
   render_button_page(uid,cid,mid,'Operations needing reconciliation',items,0,'admin'); return
 if data.startswith('adm:user:'):
  target=int(data.split(':')[-1]); u=db.user(target); b,p=db.balance(target)
  send(cid,f"<b>User details</b>\nID: <code>{target}</code>\nName: {esc(u['first_name'] if u else '')}\nUsername: @{esc(u['username'] if u else '')}\nBot credits: {b} basic / {p} premium",kb([[('Ban','adm:ban:'+str(target)),('Unban','adm:unban:'+str(target))],[('⬅ Back','adm:users')]])); return
 if data.startswith('adm:ban:') or data.startswith('adm:unban:'):
  a,t=data.split(':')[1:]; db.ban(int(t),a=='ban'); send(cid,'User updated.',back('adm:users')); return
 if data.startswith('adm:op:'):
  op=data.split(':',1)[1]; r=db.one('SELECT * FROM operations WHERE op_id=?',(op,))
  if r: send(cid,fmt(dict(r))+'\nVerify provider records before resolving. No automatic refund is made.',back('admin'))
  return

def process_message(m):
 u=m.get('from',{}); uid=u.get('id'); cid=m.get('chat',{}).get('id'); text=(m.get('text') or '').strip()
 if not uid or not cid: return
 db.upsert(u); user=db.user(uid)
 if user['banned'] and not owner(uid): send(cid,'Your access is restricted.'); return
 if text.startswith('/start'):
  db.clear_state(uid)
  try: tg.remove_keyboard(cid)
  except Exception as e: print('Reply keyboard removal:',repr(e))
  show_home(cid)
  if owner(uid): send(cid,'<b>Owner tools</b>',kb([[('Open Admin Panel','admin')]]))
  return
 if text=='/admin':
  if owner(uid) or db.allowed(uid,'panel',OWNER): send(cid,'<b>Admin Panel</b>',admin_markup(uid))
  else: send(cid,'Admin Panel permission is required.')
  return
 if text.startswith('/set ') and owner(uid):
  parts=text.split(' ',2)
  if len(parts)==3: db.set_setting(parts[1],parts[2]); send(cid,'Setting saved.')
  else: send(cid,'Usage: /set key value')
  return
 step,data=db.state(uid)
 if not step: send(cid,'Use the menu buttons.',home()); return
 if step=='launch_clan':
  op=data['op']
  try:
   result=ff.launch(data['region'],text); db.finish(op,'success','group launch confirmed'); payload=result.get('group',result) if isinstance(result,dict) else {}; gid=payload.get('group_id',payload.get('id')) if isinstance(payload,dict) else None
   if gid is not None:
    db.add_group(uid,str(gid),result)
    send(cid,'<b>Group launched</b>\n'+fmt(result)+f'\nGroup ID: <code>{esc(gid)}</code>',back())
   else:
    db.finish(op,'uncertain','launch response missing recognizable group ID')
    send(cid,'The server may have launched the group, but the response did not include a recognizable group ID. Your credits remain reserved. Contact the owner; do not retry.',back())
  except APIError as e:
   if e.uncertain: uncertain(op,cid,'group launch')
   else: db.rollback_operation(op,e.message); api_error(cid,e)
  finally: db.clear_state(uid)
  return
 if step=='coupon_basic':
  try: n=int(text); assert 0<=n<=100
  except: send(cid,'Enter a whole number from 0 to 100.'); return
  db.set_state(uid,'coupon_premium',{'basic':n}); send(cid,'Enter Premium credits (0–20).'); return
 if step=='coupon_premium':
  try: n=int(text); assert 0<=n<=20 and (n>0 or data['basic']>0)
  except: send(cid,'Enter a whole number from 0 to 20.'); return
  b=data['basic']
  try: op=db.reserve(uid,'coupon_generate',b,n,'coupon generation')
  except ValueError: send(cid,'Insufficient bot balance. Redeem a coupon or contact support.',back()); db.clear_state(uid); return
  try:
   result=ff.create_coupon(b,n); coupon=result.get('coupon',{}) if isinstance(result,dict) else {}
   if not coupon.get('code'):
    db.finish(op,'uncertain','API success response did not contain coupon.code'); send(cid,'The Main Server may have generated the coupon, but its code was missing from the response. Your credits remain reserved. Contact the owner; do not retry.',back())
   else:
    db.finish(op,'success','coupon generated'); db.save_coupon(uid,coupon.get('code'),coupon.get('basic_credits',b),coupon.get('premium_credits',n),'generated')
    send(uid,'<b>Coupon generated</b>\nCode: <code>'+esc(coupon.get('code'))+'</code>\nBasic: '+esc(coupon.get('basic_credits',b))+' | Premium: '+esc(coupon.get('premium_credits',n)))
  except APIError as e:
   if e.uncertain: uncertain(op,cid,'coupon generation')
   else: db.rollback_operation(op,e.message); api_error(cid,e)
  db.clear_state(uid); return
 if step=='coupon_redeem':
  code=text.strip().upper()
  op=db.begin_inbound(uid,'coupon_redeem','coupon code submitted'); db.save_coupon(uid,code,0,0,'redeemed','pending')
  try:
   result=ff.redeem(code)
   if not isinstance(result,dict) or 'basic_credits' not in result or 'premium_credits' not in result: raise ValueError('Missing credit fields in server response')
   b=int(result['basic_credits']); p=int(result['premium_credits'])
   if b<0 or p<0 or b+p==0: raise ValueError('Invalid credit amount in server response')
   if not db.credit_inbound(op,b,p,'redeemed coupon'): raise RuntimeError('Redemption operation was already processed')
   db.run("UPDATE coupon_records SET basic=?,premium=?,status='redeemed' WHERE tg_id=? AND code=? AND kind='redeemed'",(b,p,uid,code))
   send(uid,f'<b>Coupon redeemed successfully</b>\nYour bot balance increased.\nBasic: +{b}\nPremium: +{p}',back())
  except APIError as e:
   if e.uncertain: db.coupon_status(uid,code,'redeemed','uncertain'); uncertain(op,cid,'coupon redemption')
   else: db.coupon_status(uid,code,'redeemed','failed'); db.finish(op,'failed',e.message); api_error(cid,e)
  except Exception as e:
   db.coupon_status(uid,code,'redeemed','uncertain'); db.finish(op,'uncertain','response could not be reconciled'); print('redeem reconcile:',repr(e)); send(cid,'The server response could not be safely reconciled. Contact the owner; do not retry yet.',back())
  db.clear_state(uid); return
 if step=='coupon_cancel':
  code=text.strip().upper()
  owned=db.one("SELECT * FROM coupon_records WHERE tg_id=? AND code=? AND kind='generated' AND status='active'",(uid,code))
  if not owned: send(cid,'This coupon is not an active coupon generated by your account.',back()); db.clear_state(uid); return
  op=db.begin_inbound(uid,'coupon_cancel',code)
  try:
   result=ff.cancel_coupon(code)
   # Provider confirmed refund; atomically return the matching user's bot-side credits once.
   if not db.credit_inbound(op,int(owned['basic']),int(owned['premium']),'coupon cancellation refund','coupon_cancel_refund'):
    raise RuntimeError('Coupon cancellation local credit reconciliation failed')
   db.coupon_status(uid,code,'generated','cancelled')
   send(cid,'<b>Coupon cancelled.</b> Your bot credits have been returned.',back())
  except APIError as e:
   if e.uncertain: uncertain(op,cid,'coupon cancellation')
   else: db.finish(op,'failed',e.message); api_error(cid,e)
  except Exception as e:
   db.finish(op,'uncertain','provider cancellation succeeded or local credit update needs reconciliation')
   print('coupon cancel reconciliation:',repr(e))
   send(cid,'Cancellation needs owner verification. Do not retry this coupon yet.',back())
  db.clear_state(uid); return
 if step=='transaction_cancel':
  if not owner(uid): db.clear_state(uid); return
  op=db.begin_inbound(uid,'transaction_cancel',text)
  try:
   result=ff.cancel_transaction(text.strip()); db.finish(op,'success','transaction cancellation confirmed')
   api_view(uid,cid,lambda:result,'Transaction Cancellation Result')
  except APIError as e:
   if e.uncertain: uncertain(op,cid,'transaction cancellation')
   else: db.finish(op,'failed',e.message); api_error(cid,e); db.clear_state(uid)
  return
 if step=='glory_group':
  gid=text.strip()
  if not db.owns_group(uid,gid) and not owner(uid): send(cid,'You can only view progression for your own groups.',back()); db.clear_state(uid); return
  api_view(uid,cid,lambda:ff.glory_progression(gid),'Glory Progression')
  return
 if step=='credit_user':
  try: target=int(text); db.set_state(uid,'credit_amount',{'target':target}); send(cid,'Send: <code>basic | premium</code> (positive or negative integers).')
  except: send(cid,'Enter a numeric Telegram ID.')
  return
 if step=='credit_amount':
  try: b,p=[int(x.strip()) for x in text.split('|')]; db.adjust(data['target'],b,p,'owner_adjustment','Owner manual credit adjustment'); send(cid,'User bot balance updated.',back('admin'))
  except Exception as e: send(cid,'Could not update balance: '+esc(e))
  db.clear_state(uid); return
 if step=='role_user':
  try: target=int(text); db.set_state(uid,'role_choice',{'target':target}); send(cid,'Send role: <code>admin</code>, <code>reseller</code>, or <code>user</code>.')
  except: send(cid,'Enter a numeric Telegram ID.')
  return
 if step=='role_choice':
  if text not in ('admin','reseller','user'): send(cid,'Use admin, reseller, or user.'); return
  if text=='user': db.set_role(data['target'],'user',[]); send(cid,'User role restored.',back('admin')); db.clear_state(uid); return
  db.set_state(uid,'role_permissions',{'target':data['target'],'role':text})
  send(cid,'Send comma-separated permissions: <code>panel,users,credit,ban,broadcast,settings,cancel_tx,uncertain</code>. Grant only what this user needs.')
  return
 if step=='role_permissions':
  allowed={'panel','users','credit','ban','broadcast','settings','cancel_tx','uncertain'}
  perms=[x.strip().lower() for x in text.split(',') if x.strip()]
  if not perms or any(x not in allowed for x in perms): send(cid,'Invalid permissions. Use only the listed permission names.'); return
  db.set_role(data['target'],data['role'],sorted(set(perms)))
  send(cid,'Role and permissions saved.',back('admin')); db.clear_state(uid); return
 if step=='broadcast':
  if not owner(uid): db.clear_state(uid); return
  count=0
  for target in db.user_ids():
   try: tg.send(target,text); count+=1
   except Exception: pass
  send(cid,f'Broadcast delivered to {count} users.'); db.clear_state(uid); return
 db.clear_state(uid); send(cid,'Please start again with /start.',home())

def start_health_server():
 port=int(os.environ.get('PORT','0') or 0)
 if not port: return None
 class Handler(BaseHTTPRequestHandler):
  def do_GET(self):
   if self.path not in ('/','/health'):
    self.send_response(404); self.end_headers(); return
   body=b'ISRAFILXGLORY OK'
   self.send_response(200); self.send_header('Content-Type','text/plain; charset=utf-8')
   self.send_header('Content-Length',str(len(body))); self.end_headers(); self.wfile.write(body)
  def log_message(self,*args): pass
 server=ThreadingHTTPServer(('0.0.0.0',port),Handler)
 threading.Thread(target=server.serve_forever,daemon=True,name='render-health').start()
 print(f'Health server listening on 0.0.0.0:{port}')
 return server

def main():
 logging_msg='ISRAFILXGLORY polling started'
 print(logging_msg)
 start_health_server()
 offset=None
 while True:
  try:
   updates=tg.updates(offset or 0)
   for up in updates:
    offset=up['update_id']+1
    if 'message' in up: process_message(up['message'])
    elif 'callback_query' in up:
     q=up['callback_query']; msg=q.get('message') or {}; uid=q.get('from',{}).get('id'); cid=msg.get('chat',{}).get('id'); mid=msg.get('message_id'); data=q.get('data',''); tg.answer(q['id'])
     if uid and cid and mid: callback(uid,cid,mid,data)
  except Exception as e: print('poll error:',repr(e)); time.sleep(max(2,config.POLL_SECONDS))
if __name__=='__main__': main()
