"""One conversion per payout. The recipient transfer is always manual."""
import re
import secrets
from decimal import Decimal
from payments import fmt

SCHEMA="""
CREATE TABLE IF NOT EXISTS swaps(
 num INTEGER PRIMARY KEY REFERENCES payouts(id), asset TEXT NOT NULL, estimate TEXT NOT NULL,
 client TEXT UNIQUE NOT NULL, remote TEXT UNIQUE, state TEXT DEFAULT 'ready',
 received TEXT, updated TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS swap_preview(uid INTEGER PRIMARY KEY,cents INTEGER,asset TEXT,quantity TEXT,created INTEGER);
CREATE TABLE IF NOT EXISTS credits(ref TEXT PRIMARY KEY, actor INTEGER, target INTEGER, cents INTEGER, memo TEXT,stamp TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS spin_log(uid INTEGER, result INTEGER, stamp TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS saved_odds(ref TEXT PRIMARY KEY, factor INTEGER, bps INTEGER);
CREATE INDEX IF NOT EXISTS ledger_by_time ON ledger(stamp);
CREATE INDEX IF NOT EXISTS games_by_time ON rounds_cash(stamp);
"""
def number(v):
    if not re.fullmatch(r'[0-9]{1,18}(?:\.[0-9]{1,24})?',str(v)) or Decimal(str(v))<=0:
        raise ValueError('amount')
    return str(v)

def fields(asset,cents):
    if asset=='USDT' or not re.fullmatch('[A-Z0-9]{2,12}',asset) or cents<250:
        raise ValueError('asset')
    return dict(fromAsset='USDT',toAsset=asset,amount=fmt(cents))

def unwrap(data):
    if not isinstance(data,dict):
        raise ValueError
    for key in ('data','swap','estimate'):
        if isinstance(data.get(key),dict):
            data=data[key]
    return data

def estimate(pay,asset,cents):
    obj=unwrap(pay.request('swap/estimate',fields(asset,cents)))
    if obj.get('fromAsset','USDT')!='USDT' or obj.get('toAsset',asset)!=asset:
        raise ValueError
    if Decimal(number(obj.get('fromAmount',fmt(cents))))!=Decimal(fmt(cents)):
        raise ValueError
    return number(obj.get('toAmount'))

def register(db,num,asset,quantity):
    db.execute('INSERT INTO swaps(num,asset,estimate,client) VALUES(?,?,?,?)',
               (num,asset,number(quantity),secrets.token_hex(16)))

def find(pay,row):
    if row['remote']:
        return unwrap(pay.request('swap/'+row['remote']))
    data=pay.request('swaps')
    if isinstance(data,dict):
        data=data.get('data',data)
    if isinstance(data,dict):
        data=data.get('items',data.get('swaps',[]))
    if isinstance(data,list):
        for item in data:
            if isinstance(item,dict) and item.get('clientOrderId')==row['client']:
                return item
    raise ValueError('order not found')

def process(db,pay,num,actor,start=False,known=None):
    row=db.execute("""SELECT s.*,p.cents,p.uid FROM swaps s JOIN payouts p ON p.id=s.num
        WHERE s.num=? AND p.state='held' AND p.manager=? AND p.uid!=?""",(num,actor,actor)).fetchone()
    if not row or row['state'] in ('completed','cancelled'):
        return 'Операция недоступна.'
    def log(note):
        db.execute('INSERT INTO audit(actor,target,note) VALUES(?,?,?)',(actor,row['uid'],f'Обмен №{num} · {note}'))
    if start:
        if not db.execute("UPDATE swaps SET state='checking',updated=CURRENT_TIMESTAMP WHERE num=? AND state='ready'",(num,)).rowcount:
            return 'Обмен уже запрошен. Проверь статус.'
        log('запрос '+row['client'])
        db.commit()
    elif row['state']=='ready':
        return 'Обмен ещё не запущен.'
    try:
        if start:
            data=unwrap(pay.request('swap',dict(**fields(row['asset'],row['cents']),clientOrderId=row['client'])))
        else:
            if known is not None:
                if not re.fullmatch('[0-9A-Za-z_-]{1,100}',known):
                    raise ValueError
                data=unwrap(pay.request('swap/'+known))
                if str(data.get('id'))!=known:
                    raise ValueError
            else:
                data=find(pay,row)
        ident=str(data.get('id',''))
        state=data.get('status')
        if (not re.fullmatch('[0-9A-Za-z_-]{1,100}',ident) or row['remote'] not in (None,ident)
            or data.get('clientOrderId')!=row['client'] or data.get('fromAsset')!='USDT'
            or data.get('toAsset')!=row['asset'] or Decimal(number(data.get('fromAmount')))!=Decimal(fmt(row['cents']))
            or state not in ('pending','paused','failed','completed','cancelled')):
            raise ValueError
        received=number(data.get('toAmount')) if state=='completed' else None
    except (ValueError,TypeError,OSError,ArithmeticError,AttributeError) as err:
        code=getattr(err,'code',None)
        if start and code in (400,401,403,404,422) and hasattr(err,'read'):
            try:
                import json
                kind=json.loads(err.read()).get('type','')
                if kind in ('/api/problems/amount_more_than_app_balance','/api/problems/validation_error'):
                    db.execute("UPDATE swaps SET state='cancelled' WHERE num=? AND state='checking'",(num,))
                    log('запрос отклонён')
                    return 'Провайдер отклонил запрос. Проверь выписку перед возвратом.'
            except (ValueError,OSError,AttributeError):
                pass
        log('сверка требуется')
        return 'Статус не подтверждён. Не переводи средства. Проверь заказ в xRocket и обнови статус.'
    if db.execute("""UPDATE swaps SET remote=?,state=?,received=?,updated=CURRENT_TIMESTAMP
        WHERE num=? AND state NOT IN ('completed','cancelled')""",(ident,state,received,num)).rowcount:
        log(state)
    return 'Статус xRocket · '+state
