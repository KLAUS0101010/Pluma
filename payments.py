"""xRocket Pay Current. Денежные суммы в сотых USDT."""
import json
import re
from decimal import ROUND_UP
import sqlite3
import time
import urllib.request
from decimal import Decimal, InvalidOperation

SCHEMA = """
CREATE TABLE IF NOT EXISTS carry(uid INTEGER PRIMARY KEY, remainder INTEGER NOT NULL);

CREATE TABLE IF NOT EXISTS cash_mode(mode TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS ledger(id INTEGER PRIMARY KEY, uid INTEGER, delta INTEGER NOT NULL,
 reason TEXT, ref TEXT UNIQUE, stamp TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE INDEX IF NOT EXISTS ledger_user ON ledger(uid,id);
CREATE TABLE IF NOT EXISTS bills(ref TEXT PRIMARY KEY,uid INTEGER, cents INTEGER, asset TEXT,price TEXT NOT NULL,
 state TEXT DEFAULT 'new',remote TEXT UNIQUE,link TEXT,checked INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS payouts(id INTEGER PRIMARY KEY,uid INTEGER,cents INTEGER,
 state TEXT DEFAULT 'waiting',manager INTEGER,receipt TEXT UNIQUE,stamp TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS rounds_cash(ref TEXT PRIMARY KEY,uid INTEGER,cents INTEGER,
 game INTEGER,choice INTEGER,n INTEGER,prize INTEGER,values_json TEXT,stamp TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE INDEX IF NOT EXISTS totals ON rounds_cash(uid);
"""

def init(db,mode):
    db.executescript(SCHEMA)
    with db:
        db.execute('INSERT INTO cash_mode SELECT ? WHERE NOT EXISTS(SELECT 1 FROM cash_mode)',(mode,))
        if db.execute('SELECT mode FROM cash_mode').fetchone()[0]!=mode:
            raise SystemExit('Для разных сетей нужны разные DB_PATH.')

def fmt(c):
    return f'{c//100}.{c%100:02d}'

def amount(value):
    value=value.replace(',','.')
    if not re.fullmatch(r'[0-9]{1,6}(?:[.][0-9]{1,2})?',value):
        raise ValueError
    return int(Decimal(value)*100)

def balance(db,uid):
    return db.execute('SELECT coalesce(sum(delta),0) FROM ledger WHERE uid=?',(uid,)).fetchone()[0]

def post(db,uid,delta,note,ref):
    if not db.in_transaction or balance(db,uid)+delta<0:
        raise ValueError('Недостаточный баланс или нет транзакции')
    db.execute('INSERT INTO ledger(uid,delta,reason,ref) VALUES(?,?,?,?)',(uid,delta,note,ref))

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args):
        return None

def quote(cents,asset):
    if asset=='USDT':
        return fmt(cents)
    if asset not in ('BTC','ETH','SOL','USDC','BNB','GRAM'):
        raise ValueError
    symbol=asset+'USDT'
    with urllib.request.build_opener(NoRedirect).open('https://api.binance.com/api/v3/ticker/price?symbol='+symbol,timeout=5) as response:
        data=json.load(response)
    rate=Decimal(data['price'])
    if data['symbol']!=symbol or not rate.is_finite() or not Decimal('0.000001')<=rate<=Decimal('10000000'):
        raise ValueError
    units=(Decimal(fmt(cents))/rate).quantize(Decimal('0.00000001'),rounding=ROUND_UP)
    if units*rate>Decimal(fmt(cents))*Decimal('1.01'):
        raise ValueError
    return format(units,'f').rstrip('0').rstrip('.')

class Pay:
    def __init__(self,mode,key):
        self.mode=mode
        self.url={'live':'https://pay.api.xrocket.exchange','testnet':'https://pay.api.testnet.xrocket.exchange'}[mode]
        self.key=key
        self.pause=0
    def request(self,path,data=None):
        if self.pause>time.monotonic():
            raise OSError('Пауза API')
        req=urllib.request.Request(self.url+'/api/v1/'+path,
            data=json.dumps(data).encode() if data else None,
            headers={'Authorization':'Bearer '+self.key,'Content-Type':'application/json','Accept':'application/json'})
        try:
            with urllib.request.build_opener(NoRedirect).open(req,timeout=8) as res:
                obj=json.load(res,parse_float=Decimal)
        except urllib.error.HTTPError as exc:
            if exc.code==429:
                wait=exc.headers.get('Retry-After','60')
                self.pause=time.monotonic()+(int(wait) if wait.isdigit() else 60)
            raise
        return obj.get('invoice',obj)
    def create(self,ref,price,asset):
        return self.request('invoices',dict(clientInvoiceId=ref,priceAmount=price,
            priceCurrency=asset,payCurrencies=[asset],description='Pluma · пополнение',expiresIn=300000))
    def get(self,ref):
        return self.request('invoice?clientInvoiceId='+ref)

def matches(row,obj):
    try:
        return (obj.get('clientInvoiceId')==row['ref'] and obj.get('priceCurrency')==row['asset']
            and Decimal(str(obj['priceAmount']))==Decimal(row['price'])
            and obj.get('payCurrencies')==[row['asset']] and isinstance(obj.get('id'),str)
            and bool(obj['id']) and row['remote'] in (None,obj['id']))
    except (KeyError,InvalidOperation,TypeError,AttributeError):
        return False

def reconcile(db,ref,obj):
    with db:
        db.execute('UPDATE bills SET checked=? WHERE ref=?',(time.time_ns(),ref))
        row=db.execute('SELECT * FROM bills WHERE ref=? AND state="new"',(ref,)).fetchone()
        if not row or not matches(row,obj):
            return
        state=obj.get('status')
        if state=='paid':
            db.execute("UPDATE bills SET state='paid',remote=? WHERE ref=?",(obj['id'],ref))
            post(db,row['uid'],row['cents'],'Пополнение','in:'+obj['id'])
            parent=db.execute('SELECT parent FROM players WHERE id=?',(row['uid'],)).fetchone()
            enabled=db.execute("SELECT val FROM prefs WHERE name='refs'").fetchone()
            if parent and parent[0] and parent[0]!=row['uid'] and (not enabled or enabled[0]):
                who=parent[0]
                old=db.execute('SELECT remainder FROM carry WHERE uid=?',(who,)).fetchone()
                reward,rem=divmod(row['cents']+(old[0] if old else 0),100)
                db.execute('INSERT OR REPLACE INTO carry VALUES(?,?)',(who,rem))
                if reward:
                    post(db,who,reward,'Приглашение · 1%','ref:'+obj['id'])
            return row['uid'],row['cents']
        if state in ('expired','cancelled','canceled'):
            db.execute("UPDATE bills SET state='closed' WHERE ref=?",(ref,))

def poll(path,pay,notify):
    db=sqlite3.connect(path,timeout=45)
    db.row_factory=sqlite3.Row
    while True:
        time.sleep(1)
        try:
            row=db.execute("SELECT ref FROM bills WHERE state='new' ORDER BY checked,rowid LIMIT 1").fetchone()
            if not row:
                continue
            with db:
                db.execute('UPDATE bills SET checked=? WHERE ref=?',(time.time_ns(),row[0]))
            result=reconcile(db,row[0],pay.get(row[0]))
            if result:
                notify(*result)
        except Exception as exc:
            print('Проверка счёта:',type(exc).__name__)

def reserve(db,uid,cents):
    if cents<250 or cents>balance(db,uid):
        raise ValueError
    num=db.execute('INSERT INTO payouts(uid,cents) VALUES(?,?)',(uid,cents)).lastrowid
    post(db,uid,-cents,'Резерв №'+str(num),'out:'+str(num))
    return num

def decide(db,num,actor,op,receipt=None):
    row=db.execute('SELECT * FROM payouts WHERE id=?',(num,)).fetchone()
    if not row or actor==row['uid']:
        return False
    if op=='take':
        return bool(db.execute("UPDATE payouts SET state='held',manager=? WHERE id=? AND state='waiting'",(actor,num)).rowcount)
    if op not in ('paid','refund') or row['state']!='held' or row['manager']!=actor:
        return False
    swap=db.execute('SELECT state FROM swaps WHERE num=?',(num,)).fetchone()
    if swap and ((op=='paid' and swap[0]!='completed') or (op=='refund' and swap[0] not in ('ready','cancelled'))):
        return False
    if op=='paid':
        if not re.fullmatch('[A-Za-z0-9_-]{5,80}',receipt or ''):
            return False
        if db.execute('SELECT 1 FROM payouts WHERE receipt=?',(receipt,)).fetchone():
            return False
    else:
        receipt=None
    if not db.execute("UPDATE payouts SET state=?,receipt=? WHERE id=? AND state='held' AND manager=?",
                      (op,receipt,num,actor)).rowcount:
        return False
    post(db,row['uid'],row['cents'] if op=='refund' else 0,
         ('Возврат' if op=='refund' else 'Выплачено')+' №'+str(num),'close:'+str(num))
    return True
