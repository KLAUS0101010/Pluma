"""Pluma | личный игровой бот, Python 3.11+."""
import payments, re, threading
import html
import json
import os
import secrets
import sqlite3
import time
import urllib.request
import urllib.error


PACKS = ['CasinoBot1', 'DuckEmoji', 'FinanceEmoji', 'tgmacicons', 'RestrictedEmoji']
ROLES = {
    'game': (0, '🎰'), 'hi': (1, '🦆'), 'money': (2, '💰'),
    'menu': (3, '📋'), 'warn': (4, '⚠️'), 'gift': (1, '🎁'),
    'user': (3, '👤'), 'top': (0, '🏆'), 'vip': (2, '💎'),
    'ok': (3, '✅'), 'back': (3, '⬅️'), 'invite': (1, '🤝')}
GAMES = [('🎲','Кубик',6),('⚽','Футбол',5),('🏀','Баскетбол',5),
         ('🎯','Дартс',6),('🎳','Боулинг',6),('🎰','Слоты',64)]
RANKS = [(0,'Новичок'), (1000,'Бронза'), (5000,'Серебро'), (15000,'Золото'),
         (50000,'Платина'), (100000,'Алмаз')]
SYMS = ['BAR','🍇','🍋','7️⃣']
ADMINS = set()
PAY=None
PLAYERS=set()
ASSETS=('USDT','BTC','ETH','BNB','SOL','USDC','GRAM')
METHODS = {'1':'Stars', **{c:'xRocket · '+c for c in ('USDT','GRAM','BTC','ETH','BNB','SOL','USDC')}}
ICONS = {}
NAME = 'Pluma'
TOKEN = ''

class ApiError(Exception):
    pass

def api(method, **data):
    req = urllib.request.Request('https://api.telegram.org/bot'+TOKEN+'/'+method,
        data=json.dumps(data).encode(), headers={'Content-Type':'application/json'})
    try:
        with urllib.request.urlopen(req, timeout=45) as res:
            return json.load(res)['result']
    except urllib.error.HTTPError as e:
        raise ApiError(f'{method} HTTP {e.code}') from None
    except (OSError, ValueError, KeyError):
        raise ApiError(method+' unavailable') from None

def load_icons():
    groups = []
    for pack in PACKS:
        try:
            data = api('getStickerSet', name=pack)
        except ApiError as e:
            raise ApiError(f'{pack} · {e}') from None
        items = [s for s in data['stickers'] if s.get('custom_emoji_id') and s.get('emoji')]
        if not items:
            raise ApiError('Нет эмодзи в '+pack)
        groups.append(items)
        print(pack, len(items))
    for role, (index, symbol) in ROLES.items():
        items = groups[index]
        item = next((s for s in items if s['emoji'].strip('️') == symbol.strip('️')),items[0])
        ICONS[role] = (item['custom_emoji_id'],item['emoji'])

def icon(role):
    if role not in ICONS:
        return ROLES[role][1]
    num, emoji = ICONS[role]
    return f'<tg-emoji emoji-id="{num}">{html.escape(emoji)}</tg-emoji>'

def btn(label, action=None, role=None, style=None):
    b = dict(text=label)
    if action:
        b['callback_data'] = action
    if role in ICONS:
        b['icon_custom_emoji_id'] = ICONS[role][0]
    if style:
        b['style'] = style
    return b

def groups(items, n=2):
    return [items[i:i+n] for i in range(0,len(items),n)]

def screen(title, body, rows, back='home', role='menu'):
    if back:
        rows.append([btn('Назад',back,'back')])
    return f'{icon(role)} <b>{title}</b>\n\n{body}', dict(inline_keyboard=rows)

def options(g):
    if g == 5:
        return [(f'Три {s}',64,lambda v,i=i: v==1+21*i) for i,s in enumerate(SYMS)] + [
            ('Любая тройка',16,lambda v:(v-1)%21==0),
            ('Все разные',2.66,lambda v:len(set(reels(v)))==3),
            ('Ровно две семёрки',7.11,lambda v:reels(v).count(3)==2)]
    n = GAMES[g][2]
    labels = [f'Значение {i}' for i in range(1,n+1)]
    return [(label,n,lambda v,i=i:v==i) for i,label in enumerate(labels,1)] + (
        [('Любой гол',1.66,lambda v:v>=3),('Без гола',2.5,lambda v:v<3)] if g==1 else
        [('Чётное',n/(n//2),lambda v:v%2==0),('Нечётное',n/((n+1)//2),lambda v:v%2==1)])

def reels(v):
    return [(v-1)//k%4 for k in (1,4,16)]

def database(path):
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    db.executescript("""
    PRAGMA journal_mode=WAL;
    CREATE TABLE IF NOT EXISTS quotes(uid INTEGER PRIMARY KEY,price TEXT,stamp INTEGER);
    CREATE TABLE IF NOT EXISTS cash_proof(actor INTEGER PRIMARY KEY,num INTEGER,receipt TEXT);

    CREATE TABLE IF NOT EXISTS prefs(name TEXT PRIMARY KEY,val INTEGER);
    CREATE TABLE IF NOT EXISTS plays(uid INTEGER,game INTEGER,stake INTEGER,prize INTEGER,stamp TEXT DEFAULT CURRENT_TIMESTAMP);
    CREATE INDEX IF NOT EXISTS playtime ON plays(stamp);
    CREATE TABLE IF NOT EXISTS promos(code TEXT PRIMARY KEY,reward INTEGER,remaining INTEGER);
    CREATE TABLE IF NOT EXISTS used(code TEXT,uid INTEGER,PRIMARY KEY(code,uid));
    CREATE TABLE IF NOT EXISTS bans(uid INTEGER PRIMARY KEY);
    CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY, actor INTEGER, target INTEGER,
        note TEXT, stamp TEXT DEFAULT CURRENT_TIMESTAMP);

    CREATE TABLE IF NOT EXISTS players(
        id INTEGER PRIMARY KEY, balance INTEGER DEFAULT 1000 CHECK(balance>=0),
        turnover INTEGER DEFAULT 0, rounds INTEGER DEFAULT 0, parent INTEGER,
        spins INTEGER DEFAULT 1, bonus INTEGER DEFAULT 0, stake INTEGER DEFAULT 10,
        pending TEXT DEFAULT '', nonce TEXT DEFAULT '', joined TEXT DEFAULT CURRENT_TIMESTAMP);
    CREATE TABLE IF NOT EXISTS history(
        id INTEGER PRIMARY KEY, uid INTEGER, note TEXT, amount INTEGER,
        stamp TEXT DEFAULT CURRENT_TIMESTAMP);
    CREATE INDEX IF NOT EXISTS events ON history(uid,id);
    CREATE TABLE IF NOT EXISTS tickets(
        code TEXT PRIMARY KEY, owner INTEGER, amount INTEGER, claimed INTEGER);
    CREATE TABLE IF NOT EXISTS holds(id INTEGER PRIMARY KEY AUTOINCREMENT, uid INTEGER, amount INTEGER);
    CREATE TABLE IF NOT EXISTS seen(id INTEGER PRIMARY KEY, stamp INTEGER);
    CREATE INDEX IF NOT EXISTS seen_time ON seen(stamp);
    """)
    return db

def handle(db, uid, name, action, update, roll, callback=False):
    with db:
        sql = db.execute
        def get():
            return sql('SELECT * FROM players WHERE id=?',(uid,)).fetchone()
        def change(amount, note, who=uid):
            sql('UPDATE players SET balance=balance+? WHERE id=?',(amount,who))
            sql('INSERT INTO history(uid,note,amount) VALUES(?,?,?)',(who,note,amount))
        now = int(time.time())
        if not sql('INSERT OR IGNORE INTO seen VALUES(?,?)',(update,now)).rowcount:
            return
        sql('DELETE FROM seen WHERE stamp<?',(now-172800,))
        arg = action[7:] if action.startswith('/start ') else ''
        switches={'open':'Доступ игроков','signup':'Регистрация','gifts':'Чеки','bonus':'Бонусы','refs':'Награды за приглашения'}
        switches.update({str(i):game[1] for i,game in enumerate(GAMES)})
        cfg={**dict.fromkeys(switches,1),'limit':10000}
        cfg.update(dict(sql('SELECT * FROM prefs')))
        if uid not in ADMINS and not cfg['open']:
            return screen('Технический перерыв','Попробуй позже.',[],None)
        if not get():
            if uid not in ADMINS and not cfg['signup']:
                return screen('Регистрация приостановлена','Попробуй позже.',[],None)
            parent = None
            if cfg['refs'] and arg.startswith('i') and arg[1:].isdigit() and len(arg)<19 and arg[1:].isascii():
                pid = int(arg[1:])
                if sql('SELECT 1 FROM players WHERE id=?',(pid,)).fetchone():
                    parent = pid
                    sql('UPDATE players SET spins=spins+2 WHERE id=?',(pid,))
            sql('INSERT INTO players(id,parent) VALUES(?,?)',(uid,parent))
            change(0,'Регистрация · 1 000 фишек')
        p = get()
        bal, stake = p['balance'],p['stake']
        def alert(message,back='home'):
            return screen('Обрати внимание',message,[],back,'warn')
        def arm(prefix):
            key = secrets.token_hex(6)
            sql('UPDATE players SET nonce=? WHERE id=?',(prefix+':'+key,uid))
            return prefix+':'+key
        def wait(state):
            sql('UPDATE players SET pending=? WHERE id=?',(state,uid))
        if uid not in ADMINS and sql('SELECT 1 FROM bans WHERE uid=?',(uid,)).fetchone():
            return screen('Доступ ограничен','Профиль заблокирован.',[],None,'warn')
        if callback:
            if action.startswith('cash:') and action.split(':')[1] in ('invoice','reserve','wager','paid','refund','voidok') and action!=p['nonce']:
                return alert('Подтверждение устарело.')
            if action.split(':')[0] in ('go','yes','spin') and action!=p['nonce']:
                return alert('Кнопка устарела. Открой раздел заново.')
        else:
            commands = {'/cash':'cash','/admin':'admin','Баланс':'bank','Играть':'play','Меню':'home',
                        '/balance':'bank','/play':'play','/menu':'home','/start':'home'}
            if arg.startswith('p') and len(arg)==13:
                code=arg[1:].upper()
                promo=sql('SELECT reward FROM promos WHERE code=? AND remaining>0',(code,)).fetchone()
                if not promo or not sql('INSERT OR IGNORE INTO used VALUES(?,?)',(code,uid)).rowcount:
                    return alert('Промокод уже использован или недоступен.')
                sql('UPDATE promos SET remaining=remaining-1 WHERE code=?',(code,))
                change(promo[0],'Промокод')
                return screen('Код активирован',f'+{promo[0]} фишек',[],'bank','gift')
            if arg.startswith('c') and not cfg['gifts']:
                return alert('Чеки временно отключены.')
            if arg.startswith('c') and len(arg)==25:
                ticket = sql('SELECT * FROM tickets WHERE code=?',(arg[1:],)).fetchone()
                if not ticket or ticket['claimed'] or ticket['owner']==uid:
                    return alert('Чек недоступен или принадлежит тебе.')
                sql('UPDATE tickets SET claimed=? WHERE code=?',(uid,arg[1:]))
                change(ticket['amount'],'Чек получен')
                return screen('Чек получен',f"+{ticket['amount']} фишек",[],'bank','gift')
            if p['pending'].startswith('cash:') and action not in commands and not action.startswith('/'):
                if p['pending'].startswith('cash:reference:'):
                    if not re.fullmatch('[A-Za-z0-9_-]{5,80}',action):
                        return alert('Проверь номер перевода.','cash:queue')
                    action=p['pending']+':'+action
                else:
                    try:
                        value=payments.amount(action)
                    except ValueError:
                        return alert('Введи сумму с точностью до 0.01.','cash')
                    action=f'cash:sum:{value}:'+p['pending'][5:]
            elif action.isascii() and action.isdigit() and len(action)<=16 and p['pending']:
                action = p['pending']+':'+str(int(action))
            else:
                action = commands.get(action,'home')
        wait('')
        sql("UPDATE players SET nonce='' WHERE id=?",(uid,))
        a = action.split(':')
        page = a[0]
        if not cfg['bonus'] and page in ('bonus','claim','spin'):
            return alert('Бонусы временно отключены.')
        if not cfg['gifts'] and (page=='checks' or a[1:2]==['check']):
            return alert('Чеки временно отключены.')
        if not cfg['refs'] and page=='invite':
            return alert('Награды за приглашения временно отключены.')
        if page=='cash':
            if not PAY:
                return alert('Денежный счёт отключён.')
            op=a[1] if len(a)>1 else 'main'
            cash=payments.balance(db,uid)
            money=payments.fmt
            title='USDT' if PAY.mode=='live' else 'TESTNET · USDT'
            def view(text,rows=None,back='cash'):
                return screen(title,text,rows or [],back,'money')
            def ask(label,prefix):
                return view(label,[[btn('Подтвердить',arm(prefix),'ok')]])
            if op in ('queue','item','take','reject','refund','proof','paid','reference','stuck','void','voidok'):
                if uid not in ADMINS:
                    return alert('Доступ закрыт.')
                if op=='queue':
                    start=int(a[2]) if len(a)>2 else 0
                    records=sql("SELECT * FROM payouts WHERE state IN ('waiting','held') ORDER BY id LIMIT 9 OFFSET ?",(start,)).fetchall()
                    rows=[[btn(f"№{r['id']} · {money(r['cents'])} · "+('в работе' if r['manager'] else 'новая'),f"cash:item:{r['id']}")] for r in records[:8]]
                    if len(records)>8:
                        rows.append([btn('Далее',f'cash:queue:{start+8}')])
                    rows.append([btn('Незавершённые раунды','cash:stuck')])
                    return view('Заявки на вывод',rows,'admin')
                if op=='stuck':
                    rows=[[btn(f"{r['uid']} · {money(r['cents'])}",'cash:void:'+r['ref'])] for r in sql('SELECT * FROM rounds_cash WHERE values_json IS NULL LIMIT 20')]
                    return view('Проверь результат в чате перед возвратом.',rows,'cash:queue')
                if op in ('void','voidok'):
                    match=sql('SELECT * FROM rounds_cash WHERE ref=? AND values_json IS NULL',(a[2],)).fetchone()
                    if not match or match['uid']==uid:
                        return alert('Раунд недоступен.')
                    if op=='void':
                        return ask(f"Вернуть ставку {money(match['cents'])} игроку {match['uid']} за незавершённый раунд?",'cash:voidok:'+a[2])
                    sql("UPDATE rounds_cash SET values_json='void' WHERE ref=?",(a[2],))
                    payments.post(db,match['uid'],match['cents'],'Возврат раунда','void:'+a[2])
                    sql('INSERT INTO audit(actor,target,note) VALUES(?,?,?)',(uid,match['uid'],'Возврат '+a[2]))
                    return view('Ставка возвращена.',back='cash:queue')
                num=int(a[2])
                row=sql('SELECT * FROM payouts WHERE id=?',(num,)).fetchone()
                if not row or uid==row['uid']:
                    return alert('Нужен другой администратор.','cash:queue')
                desc=f"№{num} · {money(row['cents'])} USDT\nПолучатель xRocket · Telegram ID <code>{row['uid']}</code>"
                if op=='item':
                    rows=[]
                    if row['state']=='waiting':
                        rows=[[btn('Взять в работу',f'cash:take:{num}')]]
                    elif row['state']=='held' and row['manager']==uid:
                        desc+='\nПереведи вручную один раз. Если статус перевода неизвестен, сначала проверь выписку.'
                        rows=[[btn('Записать перевод',f'cash:proof:{num}')],[btn('Отказать и вернуть',f'cash:reject:{num}')]]
                    else:
                        desc+=f"\nСтатус {row['state']} · администратор {row['manager']}"
                    return view(desc,rows,'cash:queue')
                if op=='reject':
                    return ask(desc+'\nПодтверди, что перевода не было.',f'cash:refund:{num}')
                if op=='proof':
                    wait(f'cash:reference:{num}')
                    return view(desc+'\nПришли номер выполненного перевода (5–80 букв латиницей, цифр, _ или -).',back='cash:queue')
                if op=='reference':
                    if not re.fullmatch('[a-zA-Z0-9_-]{5,80}',a[3]):
                        return alert('Проверь номер перевода.','cash:queue')
                    sql('INSERT OR REPLACE INTO cash_proof VALUES(?, ?, ?)',(uid,num,a[3]))
                    return ask(desc+'\nПеревод '+a[3]+' уже выполнен?',f'cash:paid:{num}')
                proof=sql('SELECT receipt FROM cash_proof WHERE actor=? AND num=?',(uid,num)).fetchone()
                if not payments.decide(db,num,uid,op,proof[0] if proof else None):
                    return alert('Проверь статус, ответственного и уникальность номера.','cash:queue')
                sql('INSERT INTO audit(actor,target,note) VALUES(?,?,?)',(uid,row['uid'],f'Вывод №{num} · {op}'))
                if op=='take':
                    return view('Заявка закреплена за тобой.',[[btn('Открыть',f'cash:item:{num}')]],'cash:queue')
                return view('Статус сохранён.',back='cash:queue')
            if uid not in PLAYERS:
                return alert('Денежный счёт недоступен для этого ID.')
            if op=='main':
                held=sql("SELECT coalesce(sum(cents),0) FROM payouts WHERE uid=? AND state IN ('waiting','held')",(uid,)).fetchone()[0]
                return view(f'Доступно  <b>{money(cash)}</b>\nВ резерве  {money(held)}\nФишки не конвертируются.',[
                    [btn('Пополнить · xRocket','cash:deposit'),btn('Вывести','cash:withdraw')],
                    [btn('Денежная ставка','cash:games','game')],
                    [btn('Мои операции','cash:log'),btn('Счета','cash:bills')]],'home')
            if op=='log':
                lines=[f"{r['stamp'][5:16]} {r['reason']} {'+' if r['delta']>=0 else '-'}{money(abs(r['delta']))}" for r in sql('SELECT * FROM ledger WHERE uid=? ORDER BY id DESC LIMIT 15',(uid,))]
                return view('\n'.join(lines) or 'Операций пока нет.')
            if op=='bills':
                rows=[[dict(text=f"{money(r['cents'])} · {r['asset']}",url=r['link'])] for r in sql("SELECT * FROM bills WHERE uid=? AND state='new' AND link IS NOT NULL",(uid,))]
                return view('Ожидают оплаты' if rows else 'Нет открытых счетов.',rows)
            if op=='deposit':
                return view('Выбери валюту оплаты. Учёт в USDT.',groups([btn(c,'cash:fund:'+c) for c in ASSETS],3))
            if op in ('fund','withdraw','bet'):
                wait(action)
                return view('Введи сумму в USDT до двух знаков после запятой.\n'+{'fund':'Счёт от 1 до 1000 USDT.','withdraw':'От 0.01 USDT на свой xRocket по Telegram ID.','bet':f'Ставка от 0.01 до {money(cfg["limit"])} USDT.'}[op])
            if op in ('sum','invoice','reserve','wager'):
                cents=int(a[2])
                if op=='sum':
                    kind=a[3]
                    if kind=='fund' and a[4] in ASSETS and 100<=cents<=100000:
                        try:
                            price=payments.quote(cents,a[4])
                        except (ValueError,KeyError,TypeError,OSError,ArithmeticError):
                            return alert('Нет котировки для этой суммы и валюты. Выбери другую.','cash:deposit')
                        sql('INSERT OR REPLACE INTO quotes VALUES(?,?,?)',(uid,price,int(time.time())))
                        return ask(f'К оплате {price} {a[4]}\nЗачисление {money(cents)} USDT\nПодтверди за 60 секунд.',f'cash:invoice:{cents}:{a[4]}')
                    if not 1<=cents<=cash:
                        return alert('Проверь баланс и сумму.','cash')
                    if kind=='withdraw':
                        return ask(f'Вывести {money(cents)} USDT на xRocket ID Telegram {uid}? Сумма будет зарезервирована.',f'cash:reserve:{cents}')
                    if kind!='bet':
                        return alert('Проверь сумму пополнения.','cash')
                if op=='reserve':
                    num=payments.reserve(db,uid,cents)
                    return view(f'Заявка №{num} · {money(cents)} USDT в резерве. Решение появится в истории.')
                if op=='invoice':
                    if sql("SELECT count(*) FROM bills WHERE state='new' AND uid=?",(uid,)).fetchone()[0]>=5:
                        return alert('Уже есть пять открытых счетов.','cash:bills')
                    ref=secrets.token_hex(12)
                    q=sql('SELECT price,stamp FROM quotes WHERE uid=?',(uid,)).fetchone()
                    if not q or now-q[1]>60:
                        return alert('Котировка устарела.','cash:deposit')
                    price=q[0]
                    sql('INSERT INTO bills(ref,uid,cents,asset,price) VALUES(?,?,?,?,?)',(ref,uid,cents,a[3],price))
                    try:
                        obj=PAY.create(ref,price,a[3])
                        bill=sql('SELECT * FROM bills WHERE ref=?',(ref,)).fetchone()
                        link=obj['links']['telegramBotLink']
                        if not payments.matches(bill,obj) or not re.fullmatch(r'https://t\.me/[a-zA-Z0-9_]+\?start=[a-zA-Z0-9_-]+',link):
                            raise ValueError
                        sql('UPDATE bills SET remote=?,link=? WHERE ref=?',(obj['id'],link,ref))
                    except (OSError,ValueError,KeyError,TypeError,sqlite3.IntegrityError):
                        sql('DELETE FROM bills WHERE ref=?',(ref,))
                        return alert('Не удалось подтвердить реквизиты счёта. Ссылка не выдана.','cash')
                    return view(f'Оплата {price} {a[3]} · зачисление {money(cents)} USDT\nЗачисление после подтверждения xRocket.',[[dict(text='Оплатить',url=link)]])
                if not 1<=cents<=min(cash,cfg['limit']):
                    return alert('Проверь ставку и лимит.','cash')
                g,n,j=map(int,a[4:7] if op=='sum' else a[3:6])
                if not 0<=g<6 or not cfg[str(g)] or not 1<=n<=(2 if g==5 else 3):
                    return alert('Игра недоступна.','cash')
                label,k,win=options(g)[j]
                prize=cents*int(k**n*100)//100
                if op=='sum':
                    return ask(f'{GAMES[g][1]} · {label} · бросков {n}\nСтавка {money(cents)} USDT\nВсе совпали → {money(prize)} USDT со ставкой. Иначе потеря ставки.',f'cash:wager:{cents}:{g}:{n}:{j}')
                ref=secrets.token_hex(10)
                sql('INSERT INTO rounds_cash(ref,uid,cents,game,choice,n,prize) VALUES(?,?,?,?,?,?,?)',(ref,uid,cents,g,j,n,prize))
                payments.post(db,uid,-cents,'Ставка · '+GAMES[g][1],'bet:'+ref)
                db.commit()
                try:
                    values=[roll(GAMES[g][0]) for _ in range(n)]
                    if not all(1<=v<=GAMES[g][2] for v in values):
                        raise ApiError('dice')
                except ApiError:
                    return view(f'Раунд {ref} не завершён. Ставка ожидает проверки администратором.')
                paid=prize if all(map(win,values)) else 0
                if not sql('UPDATE rounds_cash SET values_json=? WHERE ref=? AND values_json IS NULL',(json.dumps(values),ref)).rowcount:
                    raise ValueError
                payments.post(db,uid,paid,'Итог · '+GAMES[g][1],'result:'+ref)
                return view(f"{label} · {values}\nНачислено {money(paid)} USDT\nБаланс {money(payments.balance(db,uid))} USDT",[[btn('Сыграть ещё','cash:games')]])
            if op=='games':
                return view('Выбери игру на USDT.',groups([btn(e+' '+name,f'cash:game:{i}:1') for i,(e,name,_) in enumerate(GAMES) if cfg[str(i)]]))
            if op=='game':
                g,n=map(int,a[2:4])
                if not 0<=g<6 or not cfg[str(g)] or not 1<=n<=3:
                    return alert('Игра недоступна.')
                rows=[[btn(f'Бросков · {t}',f'cash:game:{g}:{t}',style='primary' if t==n else None) for t in range(1,3 if g==5 else 4)]]
                rows+=groups([btn(f'{s} ×{int(k**n*100)/100:g}',f'cash:bet:{g}:{n}:{i}') for i,(s,k,_) in enumerate(options(g))])
                return view(GAMES[g][1]+' · должны совпасть все броски',rows,'cash:games')
            return alert('Выбери действие заново.','cash')
        if page=='admin':
            if uid not in ADMINS:
                return alert('Доступ закрыт.')
            op = a[1] if len(a)>1 else 'main'
            if op=='main':
                count, rounds, chips = sql('SELECT count(*),sum(rounds),sum(balance) FROM players').fetchone()
                banned = sql('SELECT count(*) FROM bans').fetchone()[0]
                return screen('Управление',f'Игроков  {count} · заблокировано {banned}\nРаундов  {rounds}\nФишек на руках  {chips}',[
                    [btn('Игроки','admin:list:0'),btn('Найти по ID','admin:find')],
                    [btn('Настройки','admin:settings'),btn('Отчёты','admin:report:1')],
                    [btn('Промокоды','admin:codes'),btn('Блокировки','admin:blocked')],
                    [btn('Журнал действий','admin:log')],
                    [btn('Заявки на вывод','cash:queue','money')] if PAY else [btn('Проверить кассу','in','money')]])
            def audit(note):
                sql('INSERT INTO audit(actor,target,note) VALUES(?,?,?)',(uid,0,note))
            if op=='report':
                days=int(a[2])
                if days not in (1,7,30):
                    return alert('Проверь период.','admin')
                span=f'-{days} days'
                new=sql("SELECT count(*) FROM players WHERE joined>=datetime('now',?)",(span,)).fetchone()[0]
                stats=sql("SELECT game,count(*),sum(stake),sum(prize) FROM plays WHERE stamp>=datetime('now',?) GROUP BY game ORDER BY count(*) DESC",(span,)).fetchall()
                active=sql("SELECT count(DISTINCT uid) FROM plays WHERE stamp>=datetime('now',?)",(span,)).fetchone()[0]
                lines=[f'Новых игроков  {new} · играли  {active}',f'Раундов  {sum(r[1] for r in stats)}',f'Поставлено  {sum(r[2] for r in stats)} · начислено  {sum(r[3] for r in stats)}','']
                lines += [f'{GAMES[r[0]][1]}  ·  {r[1]} раундов' for r in stats]
                return screen(f'Последние {days*24} ч','\n'.join(lines),[[btn(str(d)+' дн.',f'admin:report:{d}') for d in (1,7,30)]],'admin')
            if op=='settings':
                rows=[[btn(label+(' · вкл' if cfg[k] else ' · выкл'),f'admin:set:{k}:{1-cfg[k]}')] for k,label in switches.items()]
                rows.append([btn(f'Лимит ставки · {cfg["limit"]}','admin:limit')])
                return screen('Управление игрой','Выбери параметр для изменения.',rows,'admin')
            if op=='limit':
                wait('admin:set:limit')
                return screen('Лимит ставки','Введи максимальную ставку от 1 до 10000 фишек.',[],'admin:settings')
            if op in ('set','save'):
                k,v=a[2],int(a[3])
                if not ((k in switches and v in (0,1)) or (k=='limit' and 1<=v<=10000)):
                    return alert('Недопустимое значение.','admin:settings')
                label=switches.get(k,'Лимит ставки')
                note=label+' → '+(str(v) if k=='limit' else ('вкл' if v else 'выкл'))
                if op=='set':
                    return screen('Подтверждение',note,[[btn('Применить',arm(f'admin:save:{k}:{v}'))]],'admin:settings')
                if p['nonce']!=action:
                    return alert('Подтверждение устарело.','admin')
                sql('INSERT OR REPLACE INTO prefs VALUES(?,?)',(k,v))
                audit(note)
                return screen('Сохранено',note,[],'admin:settings')
            if op=='codes':
                rows=[[btn('Создать код','admin:make')]]
                for code,reward,left in sql('SELECT code,reward,remaining FROM promos WHERE remaining>0 ORDER BY rowid DESC LIMIT 15'):
                    rows.append([btn(f'{code} · {reward} × {left}',f'admin:promo:{code}')])
                return screen('Промокоды','Последние 15 активных кодов. Открой код для просмотра ссылки или отключения.',rows,'admin')
            if op=='make':
                if len(a)==2:
                    wait('admin:make')
                    return screen('Награда','Сколько фишек выдать каждому? От 1 до 10000.',[],'admin:codes')
                amount=int(a[2])
                if not 1<=amount<=10000:
                    return alert('Проверь награду.','admin:codes')
                if len(a)==3:
                    wait(f'admin:make:{amount}')
                    return screen('Число активаций','Введи от 1 до 1000.',[],'admin:codes')
                count=int(a[3])
                if not 1<=count<=1000:
                    return alert('Проверь количество.','admin:codes')
                return screen('Выпуск кода',f'{amount} × {count} = {amount*count} фишек',[[btn('Выпустить',arm(f'admin:issue:{amount}:{count}'))]],'admin:codes')
            if op in ('issue','stop'):
                if action!=p['nonce']:
                    return alert('Подтверждение устарело.','admin')
                if op=='stop':
                    sql('UPDATE promos SET remaining=0 WHERE code=?',(a[2],))
                    audit('Отключён код '+a[2])
                    return screen('Код отключён',a[2],[],'admin:codes')
                code=secrets.token_hex(6).upper()
                sql('INSERT INTO promos VALUES(?,?,?)',(code,int(a[2]),int(a[3])))
                audit(f'Код {code} · {a[2]} × {a[3]}')
                op='promo'
                a=['admin','promo',code]
            if op=='promo':
                item=sql('SELECT * FROM promos WHERE code=?',(a[2],)).fetchone()
                if not item:
                    return alert('Код не найден.','admin:codes')
                return screen('Промокод',f'Награда  {item[1]} · осталось {item[2]}\n<code>https://t.me/{NAME}?start=p{item[0]}</code>',[[btn('Отключить код',arm('admin:stop:'+item[0]))]],'admin:codes')
            if op in ('blocked','friends'):
                target=int(a[2]) if op=='friends' else None
                ids=sql('SELECT id FROM players WHERE parent=? ORDER BY joined DESC LIMIT 30',(target,)) if target else sql('SELECT uid FROM bans ORDER BY rowid DESC LIMIT 30')
                rows=groups([btn(str(r[0]),f'admin:user:{r[0]}') for r in ids])
                return screen('Приглашённые' if target else 'Блокировки','До 30 записей' if rows else 'Список пуст.',rows,f'admin:user:{target}' if target else 'admin')
            if op=='log':
                records = sql('SELECT * FROM audit ORDER BY id DESC LIMIT 15')
                lines = [f"{r['stamp'][5:16]} · {r['actor']} → {r['target']} · {r['note']}" for r in records]
                return screen('Журнал · UTC','\n'.join(lines) or 'Пока нет действий.',[],'admin')
            if op=='list':
                start = max(0,int(a[2]))
                people = sql('SELECT id,balance FROM players ORDER BY joined DESC,id DESC LIMIT 9 OFFSET ?',(start,)).fetchall()
                rows = [[btn(f'{r[0]}  ·  {r[1]} фишек',f'admin:user:{r[0]}')] for r in people[:8]]
                nav = []
                if start:
                    nav.append(btn('‹',f'admin:list:{start-8}'))
                if len(people)>8:
                    nav.append(btn('›',f'admin:list:{start+8}'))
                return screen('Игроки','Выбери профиль.',rows+([nav] if nav else []),'admin')
            if op=='find':
                wait('admin:user')
                return screen('Поиск','Отправь числовой Telegram ID игрока.',[],'admin')
            target = int(a[2])
            person = sql('SELECT * FROM players WHERE id=?',(target,)).fetchone()
            if not person:
                return alert('Игрок не найден.','admin')
            card = f'admin:user:{target}'
            blocked = bool(sql('SELECT 1 FROM bans WHERE uid=?',(target,)).fetchone())
            if op=='user':
                rows = [[btn('Начислить',f'admin:add:{target}'),btn('Списать',f'admin:sub:{target}')],
                        [btn('История',f'admin:history:{target}'),btn('Приглашённые',f'admin:friends:{target}')],
                        [btn('Дать вращения',f'admin:spins:{target}'),btn('Сброс таймера',f'admin:timer:{target}')]]
                if target not in ADMINS:
                    rows.append([btn('Разблокировать' if blocked else 'Заблокировать',f'admin:{"allow" if blocked else "ban"}:{target}')])
                return screen(f'Игрок {target}',f"Вращения  {person['spins']}\nБаланс  {person['balance']}\nРаунды  {person['rounds']}\nОборот  {person['turnover']}\nРегистрация  {person['joined'][:10]}\n"+('Заблокирован' if blocked else 'Активен'),rows,'admin')
            if op=='history':
                events = sql('SELECT note,amount FROM history WHERE uid=? ORDER BY id DESC LIMIT 12',(target,))
                return screen(f'Операции · {target}','\n'.join(f'{r[0]}  {r[1]:+}' for r in events),[],card)
            labels = {'spins':'Выдать вращения','timer':'Сброс таймера','ban':'Заблокировать','allow':'Разблокировать','add':'Начислить','sub':'Списать'}
            if op=='apply':
                if action!=p['nonce']:
                    return alert('Подтверждение устарело.','admin')
                kind, qty = a[3],int(a[4])
            else:
                kind = op
                if kind in ('add','sub','spins') and len(a)==3:
                    wait(action)
                    return screen(labels[kind],f'Игрок {target}\nВведи количество от 1 до 100000.',[],card)
                qty = int(a[3]) if kind in ('add','sub','spins') else 0
            if kind not in labels or (kind in ('ban','allow') and target in ADMINS):
                return alert('Действие недоступно.','admin')
            if kind in ('add','sub','spins') and (not 1<=qty<=100000 or (kind=='sub' and qty>person['balance'])):
                return alert('Проверь сумму и баланс.',card)
            note = labels[kind]+(f' · {qty}' if qty else '')
            if op!='apply':
                token = arm(f'admin:apply:{target}:{kind}:{qty}')
                return screen('Подтверждение',f'{note}\nИгрок {target}',[[btn('Подтвердить',token,'ok')]],card)
            if kind=='spins':
                sql('UPDATE players SET spins=spins+? WHERE id=?',(qty,target))
            elif kind=='timer':
                sql('UPDATE players SET bonus=0 WHERE id=?',(target,))
            elif kind=='ban':
                sql('INSERT OR IGNORE INTO bans VALUES(?)',(target,))
                sql("UPDATE players SET nonce='',pending='' WHERE id=?",(target,))
            elif kind=='allow':
                sql('DELETE FROM bans WHERE uid=?',(target,))
            else:
                change(qty if kind=='add' else -qty,'Администратор',target)
            sql('INSERT INTO audit(actor,target,note) VALUES(?,?,?)',(uid,target,note))
            return screen('Выполнено',f'{note} · {target}',[],card)
        if page=='home':
            return screen('Pluma · '+html.escape(name),f'{icon("money")} Баланс  <b>{bal:,}</b> фишек\n{icon("warn")} Фишки · без обмена на деньги',[
                [btn('Играть','play','game','primary')],
                [btn('VIP-клуб','vip','vip'),btn('Профиль','profile','user')],
                [btn('Бонус-спин','bonus','gift'),btn('Пригласить','invite','invite')],
                [btn('Чеки','checks','money'),btn('Топ игроков','top','top')],
                [btn('Правила','rules','warn')]]+([[btn('Счёт USDT','cash','money','primary')]] if PAY and uid in PLAYERS else [])+([[btn('Администрирование','admin','user')]] if uid in ADMINS else []),None,'hi')
        if page=='rules':
            return screen('Правила','Фишки и счёт USDT раздельны. Фишки не обмениваются на деньги.\n\nTelegram присылает результат каждого броска. Для серии должны совпасть все броски. Множитель включает ставку, выплата округляется вниз до целого.\n\nТоп показывает оборот за всё время. В рейтинге виден только игровой номер.',[],role='warn')
        if page=='profile':
            return screen('Профиль',f"ID  <code>{uid}</code>\nС нами с {p['joined'][:10]}\n\nБаланс  {bal}\nОборот  {p['turnover']}\nРаундов  {p['rounds']}",[[btn('Баланс','bank','money'),btn('История','log','menu')]],role='user')
        if page=='vip':
            score = p['turnover']
            i = max(j for j,(limit,_) in enumerate(RANKS) if score>=limit)
            body = f'<b>{RANKS[i][1]}</b> · оборот {score}\n'
            if i+1<len(RANKS):
                limit,title = RANKS[i+1]
                body += f'До ранга «{title}» ещё {limit-score}\n'+'▰'*int(10*score/limit)+'▱'*(10-int(10*score/limit))
            return screen('VIP-клуб',body+'\n\nЗа каждый новый ранг +2 вращения.',[],role='vip')
        if page=='invite':
            count = sql('SELECT count(*) FROM players WHERE parent=?',(uid,)).fetchone()[0]
            return screen('Приглашения',f'Пришло друзей  {count}\nЗа каждого нового игрока +2 вращения.\n\n<code>https://t.me/{NAME}?start=i{uid}</code>',[],role='invite')
        if page=='top':
            rows = sql('SELECT rowid AS num,turnover FROM players WHERE turnover>0 ORDER BY turnover DESC,id LIMIT 10')
            import hashlib
            lines = [f"{i}. Игрок {hashlib.sha256(str(r[0]).encode()).hexdigest()[:6]}   ·   {r[1]}" for i,r in enumerate(rows,1)]
            return screen('Топ по обороту','\n'.join(lines) or 'Сыграй первым!',[],role='top')
        if page=='log':
            rows = sql('SELECT * FROM history WHERE uid=? ORDER BY id DESC LIMIT 12',(uid,))
            return screen('Последние операции · UTC','\n'.join(f"{r['stamp'][5:16]}  {r['note']}  <b>{r['amount']:+}</b>" for r in rows),[],'bank','money')
        if page=='bank':
            held = [[btn(f'Завершить · {r[1]}',f'finish:{r[0]}'),btn('Отменить',f'undo:{r[0]}')] for r in sql('SELECT id,amount FROM holds WHERE uid=? LIMIT 10',(uid,))]
            rows = [[btn('История','log','menu'),btn('Бонус','bonus','gift')]]
            if PAY and uid in PLAYERS:
                rows.insert(0,[btn('Счёт USDT','cash','money')])
            if uid in ADMINS and not PAY:
                rows.append([btn('Тест пополнения','in'),btn('Тест вывода','out')])
            return screen('Баланс',f'<b>{bal} фишек</b>\nОбмена на деньги нет.',rows+held,'home','money')
        if page in ('in','out','coins','nets','amount','yes') and not (page in ('amount','yes') and a[1:3]==['check','0']):
            if PAY or uid not in ADMINS or page=='nets':
                return alert('Способ недоступен.','bank')
            if page in ('amount','yes') and (a[1] not in ('in','out') or a[2] not in METHODS):
                return alert('Способ недоступен. Выбери другой.','bank')
        if page in ('in','out'):
            return screen('Проверка кассы','Симуляция на игровых фишках. Деньги не переводятся.',[[btn('xRocket','coins:'+page),btn('Stars',f'amount:{page}:1')]],'bank','money')
        if page=='coins' and a[1] in ('in','out'):
            rows = groups([btn(c,f'amount:{a[1]}:{c}') for c in METHODS if c!='1'],3)
            return screen('xRocket · валюта','Симуляция без перевода денег.',rows,a[1],'money')
        if page=='checks':
            return screen('Чеки','Передай фишки по одноразовой ссылке. Её может активировать любой другой игрок.',[[btn('Создать чек','amount:check:0','gift')]])
        if page=='amount':
            mode, idx = a[1:3]
            dest = 'Чек' if mode=='check' else METHODS[idx]
            if len(a)==3:
                wait(action)
                return screen(dest,'Введи от 10 до 100000 фишек или выбери сумму.',groups([btn(str(x),action+':'+str(x)) for x in [10,250,500,1000,2500,5000]],3),'checks' if mode=='check' else mode,'money')
            amount = int(a[3])
            if not 10<=amount<=100000 or (mode!='in' and amount>bal):
                return alert('Проверь сумму и доступный баланс.',':'.join(a[:3]))
            confirm = arm(f'yes:{mode}:{idx}:{amount}')
            label = {'in':'Пополнить','out':'Списать','check':'Создать чек'}[mode]
            return screen('Подтверждение',f'{label} · {dest}\n<b>{amount} фишек</b>\nБез перевода денег.',[[btn(label,confirm,'ok','success')]],':'.join(a[:3]),'money')
        if page=='yes':
            mode,idx,amount = a[1],a[2],int(a[3])
            if mode!='in' and amount>bal:
                return alert('Недостаточно фишек.','bank')
            if mode=='check':
                key = secrets.token_hex(12)
                change(-amount,'Чек создан')
                sql('INSERT INTO tickets VALUES(?,?,?,NULL)',(key,uid,amount))
                return screen('Чек',f'{amount} фишек\n<code>https://t.me/{NAME}?start=c{key}</code>',[],'checks','gift')
            if mode=='out':
                change(-amount,'Резерв · '+METHODS[idx])
                sql("INSERT INTO holds(uid,amount) VALUES(?,?)",(uid,amount))
                key = sql('SELECT last_insert_rowid()').fetchone()[0]
                return screen('Резерв создан',f'{amount} фишек · симуляция',[[btn('Завершить',f'finish:{key}'),btn('Отменить',f'undo:{key}')]],'bank','money')
            change(amount,'Тест · '+METHODS[idx])
            return screen('Тестовое зачисление',f'Баланс  {bal+amount} фишек',[],'bank','money')
        if page in ('finish','undo'):
            row = sql('DELETE FROM holds WHERE uid=? AND id=? RETURNING amount',(uid,int(a[1]))).fetchone()
            if not row:
                return alert('Резерв уже закрыт.','bank')
            change(row[0] if page=='undo' else 0,'Отмена' if page=='undo' else 'Тестовый вывод')
            return screen('Резерв закрыт',f"Баланс  {get()['balance']} фишек",[],'bank','money')
        if page in ('bonus','claim'):
            if page=='claim' and now>=p['bonus']:
                sql('UPDATE players SET spins=spins+1,bonus=? WHERE id=?',(now+21600,uid))
                p = get()
            left = max(0,p['bonus']-now)
            hint = f'Через {left//3600} ч {(left//60)%60} мин' if left else 'Забрать вращение'
            rows = [[btn(hint,'claim','gift')]]
            if p['spins']:
                rows.insert(0,[btn('Крутить',arm('spin'),'game','success')])
            return screen('Бонус-спин',f"Доступно  {p['spins']}\n\n777 → 1000 фишек\nДругая тройка → 250\nОстальные → 10\n\nНовое вращение каждые 6 часов.",rows,role='gift')
        if page=='spin' and p['spins']:
            v = roll('🎰')
            reward = 1000 if v==64 else 250 if (v-1)%21==0 else 10
            sql('UPDATE players SET spins=spins-1 WHERE id=?',(uid,))
            change(reward,'Бонус')
            return screen('Бонус',f'+{reward} фишек',[],'bonus','gift')
        cap=cfg['limit']
        if page=='stake':
            if len(a)==1:
                wait('stake')
                return screen('Ставка',f'Введи от 1 до {cap} фишек. Доступно {bal}.',groups([btn(str(x),f'stake:{x}') for x in (1,10,25,50,100,500) if x<=cap],3),'play','money')
            stake = int(a[1])
            if not 1<=stake<=min(bal,cap):
                return alert('Проверь сумму и баланс.','stake')
            sql('UPDATE players SET stake=? WHERE id=?',(stake,uid))
            page = 'play'
        body = f'Ставка  <b>{stake}</b>   ·   Баланс  <b>{bal}</b>'
        if page=='play':
            rows = groups([btn(f'{e} {label}',f'game:{i}:1') for i,(e,label,_) in enumerate(GAMES) if cfg[str(i)]])
            return screen('Выбери игру',body,rows+[[btn('Изменить ставку','stake','money')]],role='game')
        if page in ('game','pick','go'):
            g,n = map(int,a[1:3])
            if not 0<=g<len(GAMES) or not cfg.get(str(g)) or not 1<=n<=(2 if g==5 else 3):
                return alert('Игра недоступна.','play')
            if stake>cap:
                return alert(f'Лимит ставки {cap}. Выбери новую сумму.','stake')
            emoji,label,size = GAMES[g]
            opts = options(g)
            parent = f'game:{g}:{n}'
            if page=='game':
                tabs = [btn(e,f'game:{j}:1',style='primary' if j==g else None) for j,(e,_,_) in enumerate(GAMES) if cfg[str(j)]]
                counts = [btn(f'Бросков · {j}',f'game:{g}:{j}',style='primary' if j==n else None) for j in range(1,3 if g==5 else 4)]
                picks = [btn(f'{s} ×{int(k**n*100)/100:g}',f'pick:{g}:{n}:{j}') for j,(s,k,_) in enumerate(opts)]
                rows = [tabs,counts]+groups(picks[:4 if g==5 else 6])+[[b] for b in picks[4 if g==5 else 6:]]
                return screen(label,body+'\n\nВыбери исход для каждого броска.',rows,'play','game')
            j = int(a[3])
            title,k,win = opts[j]
            mult = int(k**n*100)
            prize = stake*mult//100
            if stake>bal:
                return alert('Недостаточно фишек.','bank')
            if page=='pick':
                return screen(label,body+f'\n\n{title} · бросков {n}\nЕсли совпадут все, получишь {prize}.',[[btn('Сыграть',arm(f'go:{g}:{n}:{j}'),'game','success')]],parent,'game')
            values = [roll(emoji) for _ in range(n)]
            if not all(1<=v<=size for v in values):
                raise ApiError('dice')
            paid = prize if all(map(win,values)) else 0
            sql('INSERT INTO plays(uid,game,stake,prize) VALUES(?,?,?,?)',(uid,g,stake,paid))
            change(paid-stake,label+' · '+str(stake)+' → '+str(paid))
            extra = 2*sum(p['turnover']<limit<=p['turnover']+stake for limit,_ in RANKS)
            sql('UPDATE players SET turnover=turnover+?,rounds=rounds+1,spins=spins+? WHERE id=?',(stake,extra,uid))
            result = '  /  '.join(' '.join(SYMS[z] for z in reels(v)) if g==5 else str(v) for v in values)
            detail = f'{label} · {title}\n<b>{result}</b>\n\nСтавка  {stake}\nНачислено  {paid}\nБаланс  {bal+paid-stake}'
            if extra:
                detail += f'\nНовый ранг! +{extra} вращений'
            return screen('Победа!' if paid else 'Итог раунда',detail,[[btn('Ещё раз',f'pick:{g}:{n}:{j}','game'),btn('Другие игры','play')]],parent,'top' if paid else 'game')
        return alert('Открой меню заново.')

def process(db, update):
    cb = update.get('callback_query')
    msg = cb.get('message',{}) if cb else update.get('message',{})
    user = (cb or msg).get('from',{})
    uid = user.get('id')
    if msg.get('chat',{}).get('type')!='private' or uid!=msg['chat']['id']:
        return
    action = cb['data'] if cb else msg.get('text','').strip()
    if cb:
        try:
            api('answer' + 'CallbackQuery',callback_query_id=cb['id'])
        except ApiError:
            pass
    elif action.startswith('/start') or action=='/menu':
        keyboard = [[btn('Баланс',role='money'),btn('Играть',role='game'),btn('Меню',role='menu')]]
        api('sendMessage',chat_id=uid,text='Pluma · игровые фишки',reply_markup=dict(keyboard=keyboard,resize_keyboard=True,is_persistent=True))
    def roll(e):
        return api('sendDice',chat_id=uid,emoji=e)['dice']['value']
    try:
        result = handle(db,uid,user.get('first_name','Игрок'),action,update['update_id'],roll,bool(cb))
    except (ValueError,IndexError,KeyError,OverflowError):
        result = screen('Меню обновилось','Вернись на главный экран.',[])
    if not result:
        return
    body, markup = result
    params = dict(chat_id=uid,text=body,parse_mode='HTML',reply_markup=markup)
    if cb and not action.startswith(('go:','spin:','cash:wager:')):
        try:
            api('editMessageText',message_id=msg['message_id'],**params)
            return
        except ApiError:
            pass
    api('sendMessage',**params)

def main():
    global TOKEN, NAME, ADMINS, PAY, PLAYERS, ASSETS
    from settings import config
    TOKEN,ADMINS,path,params=config(full=True)
    mode,key,ids,assets=params
    if mode!='off':
        if mode not in ('live','testnet') or not key or not ADMINS:
            raise SystemExit('Проверь PAYMENT_MODE, XROCKET_API_KEY, ADMIN_ID.')
        PLAYERS={int(v) for v in ids.replace(',',' ').split()}
        ASSETS=tuple(c for c in ASSETS if c in assets.upper().replace(',',' ').split())
        if not PLAYERS or not ASSETS:
            raise SystemExit('Укажи CASH_USER_IDS и PAY_ASSETS.')
        PAY=payments.Pay(mode,key)
    if not ADMINS:
        print('Админка отключена. Укажи ADMIN_ID.')
    NAME = api('getMe')['username']
    load_icons()
    api('setMyCommands',commands=[dict(command=k,description=v) for k,v in [('menu','Меню'),('play','Играть'),('balance','Баланс')]])
    db = database(path)
    if PAY:
        payments.init(db,mode)
        def notify(uid,cents):
            api('sendMessage',chat_id=uid,text=f'{mode} · Зачислено {payments.fmt(cents)} USDT')
        threading.Thread(target=payments.poll,args=(path,PAY,notify),daemon=True).start()
    offset = None
    print('@'+NAME+' · готов')
    while True:
        try:
            updates = api('getUpdates',offset=offset,timeout=25,allowed_updates=['message','callback_query'])
        except ApiError as e:
            print(e)
            time.sleep(5)
            continue
        for u in updates:
            try:
                process(db,u)
            except (ApiError,sqlite3.Error) as e:
                print(type(e).__name__,str(e))
                time.sleep(1)
            offset = u['update_id']+1

if __name__=='__main__':
    main()
