"""Pluma | личный игровой бот, Python 3.11+."""
import payments, re, threading, exchange, reports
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
import urllib.parse
from games import GAMES,options,outcome,multiplier,ORDER
LINKS={}
ROLES.update({f'g{i}':(0,e) for i,(e,_,_) in enumerate(GAMES)})
ROLES.update({'news':(3,'📢'),'chat':(3,'💬'),'events':(0,'🎲'),'rocket':(2,'🚀')})
ADMINS = set()
PAY=None
PLAYERS=set()
ASSETS=('USDT','BTC','ETH','BNB','SOL','USDC','GRAM')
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
        items=[s for s in data['stickers'] if s.get('custom_emoji_id') and s.get('emoji') and (s.get('is_animated') or s.get('is_video'))]
        groups.append(items)
        print(pack,'анимаций',len(items))
    ICONS.clear()
    for role,(idx,symbol) in ROLES.items():
        items=groups[idx]
        item=next((x for x in items if x['emoji'].strip('️')==symbol.strip('️')),None)
        if item is None and items and not role[1:].isdigit():
            item=items[0]
        if item:
            ICONS[role]=(item['custom_emoji_id'],item['emoji'])

def icon(role):
    if role not in ICONS:
        return ''
    num,emoji=ICONS[role]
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

def database(path):
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    db.executescript("""
    PRAGMA journal_mode=WAL;
    CREATE TABLE IF NOT EXISTS quotes(uid INTEGER PRIMARY KEY,price TEXT,stamp INTEGER);
    CREATE TABLE IF NOT EXISTS cash_proof(actor INTEGER PRIMARY KEY,num INTEGER,receipt TEXT);

    CREATE TABLE IF NOT EXISTS announcements(id INTEGER PRIMARY KEY, body TEXT NOT NULL);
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
    db.executescript(payments.SCHEMA+exchange.SCHEMA)
    with db:
        if db.execute('PRAGMA user_version').fetchone()[0]<2:
            db.execute("UPDATE players SET nonce='',pending='',bonus=0")
            db.execute('PRAGMA user_version=2')
    with db:
        if db.execute('PRAGMA user_version').fetchone()[0]<3:
            db.execute("UPDATE players SET nonce='',pending=''")
            db.execute('PRAGMA user_version=3')
    return db

def handle(db, uid, name, action, update, roll, callback=False,premium=False):
    with db:
        sql = db.execute
        def get():
            return sql('SELECT * FROM players WHERE id=?',(uid,)).fetchone()
        now = int(time.time())
        if not sql('INSERT OR IGNORE INTO seen VALUES(?,?)',(update,now)).rowcount:
            return
        sql('DELETE FROM seen WHERE stamp<?',(now-172800,))
        arg = action[7:] if action.startswith('/start ') else ''
        switches={'open':'Доступ игроков','signup':'Регистрация','deposits':'Пополнения','swap':'Обмен при выводе','bets':'Новые ставки','events':'Публикации','bonus':'Бонусы','refs':'Награды за приглашения'}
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
            sql('INSERT INTO players(id,parent,balance,spins) VALUES(?,?,0,0)',(uid,parent))
        p = get()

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
            if action.startswith(('admin:commit:','admin:grant:','cash:convert:')) and action!=p['nonce']:
                return alert('Подтверждение устарело.')
            if action.startswith('cash:') and action.split(':')[1] in ('invoice','reserve','wager','paid','refund','voidok') and action!=p['nonce']:
                return alert('Подтверждение устарело.')
            if action.split(':')[0] in ('go','yes','spin') and action!=p['nonce']:
                return alert('Кнопка устарела. Открой раздел заново.')
        else:
            commands = {'/cash':'cash','/admin':'admin','Баланс':'bank','Играть':'play','Меню':'home',
                        '/balance':'bank','/play':'play','/menu':'home','/start':'home'}
            if uid in ADMINS and p['pending'].startswith('admin:credit:') and action not in commands and not action.startswith('/'):
                try:
                    value=payments.amount(action)
                except ValueError:
                    return alert('Введи сумму в USDT, например 2,50.','admin')
                action=p['pending']+':'+str(value)
            elif p['pending'].startswith('cash:') and action not in commands and not action.startswith('/'):
                if p['pending'].startswith(('cash:reference:','cash:lookup:')):
                    if not re.fullmatch('[A-Za-z0-9_-]{1,100}',action):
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
        if not cfg['refs'] and page=='invite':
            return alert('Награды за приглашения временно отключены.')
        total,turn=sql("SELECT count(*),coalesce(sum(cents),0) FROM rounds_cash WHERE uid=? AND values_json IS NOT NULL AND values_json!='void'",(uid,)).fetchone()
        money=payments.fmt
        cash=payments.balance(db,uid)
        unit='USDT' if not PAY or PAY.mode=='live' else 'USDT · TESTNET'
        allowed=PLAYERS is None or uid in PLAYERS
        if page=='home':
            rows=[[btn('VIP-клуб','vip','vip'),btn('Профиль','profile','user')],
                  [btn('Бонус-спин','bonus','gift'),btn('Пригласить','invite','invite')]]
            def link(k,label,role):
                button=btn(label,None if LINKS.get(k) else 'missing',role)
                if LINKS.get(k):
                    button['url']=LINKS[k]
                return button
            rows.extend([[link('NEWS_URL','Новости','news'),link('CHAT_URL','Чат','chat')],
                         [link('EVENTS_URL','Игровые события','events')]])
            return screen('Pluma',f'Баланс  <b>{money(cash)} {unit}</b>',rows,None,'hi')
        if page=='missing':
            return alert('Ссылка пока не настроена.')
        if page=='withdrawals':
            lines=[]
            for row in sql('SELECT p.*,s.asset,s.received,s.state phase FROM payouts p LEFT JOIN swaps s ON p.id=s.num WHERE p.uid=? ORDER BY p.id DESC LIMIT 12',(uid,)):
                text=f"№{row['id']} · {money(row['cents'])} USDT · {row['state']}"
                if row['asset']:
                    text+=f" · {row['received'] or row['phase']} {row['asset']}"
                lines.append(text)
            return screen('Мои выводы','\n'.join(lines) or 'Нет заявок.',[],'profile')
        if page=='profile':
            deposits=sql("SELECT coalesce(sum(cents),0) FROM bills WHERE uid=? AND state='paid'",(uid,)).fetchone()[0]
            outs=sql("SELECT coalesce(sum(cents),0) FROM payouts WHERE uid=? AND state='paid'",(uid,)).fetchone()[0]
            reserved=sql("SELECT coalesce(sum(cents),0) FROM payouts WHERE uid=? AND state IN ('waiting','held')",(uid,)).fetchone()[0]
            body=(f"<code>{uid}</code> · с {p['joined'][:10]}\nБаланс  {money(cash)} {unit}\n"
                  f"Оборот  {money(turn)}\nРаундов  {total}\nПополнения  {money(deposits)}\nВыводы  {money(outs)}\nВ резерве  {money(reserved)}")
            return screen(html.escape(name)+(' · VIP' if turn>=10000 else ''),body,[[btn('Операции','cash:log'),btn('Счета','cash:bills')],[btn('Мои выводы','withdrawals')]],role='user')
        if page=='vip':
            filled=min(10,turn//1000)
            status='VIP активен' if turn>=10000 else f'До VIP осталось {money(10000-turn)} USDT'
            bar='▰'*filled+'▱'*(10-filled)
            return screen('VIP-клуб',f'Оборот  {money(turn)} / 100 {unit}\n{bar}  {min(turn,10000)/100:g}%\n\n{status}',[],role='vip')
        if page=='invite':
            count=sql('SELECT count(*) FROM players WHERE parent=?',(uid,)).fetchone()[0]
            income=sql("SELECT coalesce(sum(delta),0) FROM ledger WHERE uid=? AND ref LIKE 'ref:%'",(uid,)).fetchone()[0]
            url=f'https://t.me/{NAME}?start=i{uid}'
            return screen('Пригласить',f'1% от подтверждённых пополнений друзей\n\nПриглашено  {count}\nНачислено  {money(income)} {unit}',
                [[dict(text='Отправить ссылку',url='https://t.me/share/url?'+urllib.parse.urlencode({'url':url}),style='primary')],
                 [dict(text='Копировать ссылку',copy_text=dict(text=url))]],role='invite')
        if page in ('bonus','spin'):
            desc='Только для Telegram Premium\n\n777 → 0,50 USDT\nОдин спин раз в 6 часов.'
            if not premium:
                return screen('Бонус-спин',desc,[],role='gift')
            if not PAY or not allowed:
                return alert('Счёт недоступен.')
            left=max(0,p['bonus']-now)
            if left:
                return screen('Бонус-спин',desc+f'\n\nСледующий через {left//3600:02}:{left//60%60:02}:{left%60:02}',[],role='gift')
            if page=='bonus':
                return screen('Бонус-спин',desc,[[btn('Крутить',arm('spin'),'game','primary')]],role='gift')
            if action!=p['nonce']:
                return alert('Открой бонус заново.')
            v=roll('🎰')
            result=outcome(5,v)
            sql('INSERT INTO spin_log(uid,result) VALUES(?,?)',(uid,v))
            sql('UPDATE players SET bonus=? WHERE id=?',(now+21600,uid))
            if v==64:
                payments.post(db,uid,50,'Бонус 777','spin:'+action)
                result+='\n+0,50 USDT'
            else:
                result+='\nБез выигрыша'
            return screen('Бонус-спин',result+'\nСледующий через 6 часов.',[],role='gift')
        if page=='play':
            a=['cash','games']
            page='cash'
        if page=='bank':
            page='cash'
            a=['cash']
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
            if op in ('swap','convert','refresh','locate','lookup','queue','item','take','reject','refund','proof','paid','reference','stuck','void','voidok'):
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
                change=sql('SELECT * FROM swaps WHERE num=?',(num,)).fetchone()
                if change:
                    desc+=f"\nОбмен {change['state']} · {change['asset']}\nЗаказ <code>{change['client']}</code>"
                    if change['state']=='completed':
                        desc+=f"\nПеревести ровно <b>{change['received']} {change['asset']}</b> вместо USDT."
                    else:
                        desc+=f"\nПредварительно {change['estimate']} {change['asset']}"
                if op in ('swap','convert','refresh','locate','lookup'):
                    if not change or row['manager']!=uid or row['state']!='held':
                        return alert('Заявка недоступна.','cash:queue')
                    if op=='locate':
                        wait(f'cash:lookup:{num}')
                        return view('Введи ID обмена xRocket из выписки.',back=f'cash:item:{num}')
                    if op in ('swap','convert') and not cfg['swap']:
                        return alert('Обмен приостановлен.','cash:queue')
                    if op=='swap':
                        return ask(desc+'\nОбменять средства приложения по текущему курсу? Это реальная операция в live. Получателю средства переводятся отдельно.',f'cash:convert:{num}')
                    result=exchange.process(db,PAY,num,uid,start=op=='convert',known=a[3] if op=='lookup' else None)
                    return view(result,[[btn('Открыть заявку',f'cash:item:{num}')]],'cash:queue')
                if op=='item':
                    rows=[]
                    if row['state']=='waiting':
                        rows=[[btn('Взять в работу',f'cash:take:{num}')]]
                    elif row['state']=='held' and row['manager']==uid:
                        if change and change['state']!='completed':
                            state=change['state']
                            if state=='ready':
                                rows.append([btn('Подготовить обмен',f'cash:swap:{num}')])
                            if state in ('ready','cancelled'):
                                rows.append([btn('Отказать и вернуть',f'cash:reject:{num}')])
                            else:
                                rows.append([btn('Проверить статус',f'cash:refresh:{num}')])
                                if not change['remote']:
                                    rows.append([btn('Сверить по ID обмена',f'cash:locate:{num}')])
                            return view(desc+'\nНе переводи средства до завершения обмена.',rows,'cash:queue')
                        desc+='\nПереведи вручную один раз. Если статус перевода неизвестен, сначала проверь выписку.'
                        rows=[[btn('Записать перевод',f'cash:proof:{num}')],[btn('Отказать и вернуть',f'cash:reject:{num}')]]
                        if change:
                            rows=rows[:1]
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
            if not allowed:
                return alert('Денежный счёт недоступен для этого ID.')
            if op in ('deposit','fund','invoice') and not cfg['deposits']:
                return alert('Новые пополнения приостановлены.','cash')
            if op in ('games','game','bet','wager') and not cfg['bets']:
                return alert('Новые ставки приостановлены.')
            if op=='main':
                return screen('Баланс',f'<b>{money(cash)} {unit}</b>',[[btn('Пополнить','cash:deposit','money'),btn('Вывести','cash:withdraw','money')]],role='money')
            if op=='log':
                lines=[f"{r['stamp'][5:16]} {r['reason']} {'+' if r['delta']>=0 else '-'}{money(abs(r['delta']))}" for r in sql('SELECT * FROM ledger WHERE uid=? ORDER BY id DESC LIMIT 15',(uid,))]
                return view('\n'.join(lines) or 'Операций пока нет.')
            if op=='bills':
                rows=[[dict(text=f"{money(r['cents'])} · {r['asset']}",url=r['link'])] for r in sql("SELECT * FROM bills WHERE uid=? AND state='new' AND link IS NOT NULL",(uid,))]
                return view('Ожидают оплаты' if rows else 'Нет открытых счетов.',rows)
            if op=='deposit':
                return screen('Пополнение · xRocket','Выбери валюту оплаты',groups([btn(c,'cash:fund:'+c) for c in ASSETS]),'cash','money')
            if op in ('fund','withdraw','bet'):
                if op=='bet':
                    g,n,j=map(int,a[2:5])
                    if not (0<=g<6 and cfg[str(g)] and 1<=n<=(3 if g==0 else 2) and j in ORDER[g]):
                        return alert('Недоступный исход.')
                    wait(action)
                    label,k,_=options(g)[j]
                    factor=reports.odds(g,j,n,cfg.get(f'rtp{g}',0))
                    return screen(GAMES[g][1],f'{label} ×{factor/100:g} · бросков {n}\nБаланс {money(cash)} {unit}\nВведи ставку до {money(min(cash,cfg["limit"]))} USDT.',[],f'cash:game:{g}:{n}',f'g{g}')
                wait(action)
                return view('Введи сумму в USDT до двух знаков после запятой.\n'+{'fund':'Счёт от 1 до 1000 USDT.','withdraw':'Минимум 2,50 USDT. Далее выбери валюту получения.','bet':f'Ставка от 0.01 до {money(cfg["limit"])} USDT.'}[op])
            if op=='quote':
                cents,asset=int(a[2]),a[3]
                if not cfg['swap'] or asset not in ASSETS or asset=='USDT' or not 250<=cents<=cash:
                    return alert('Обмен недоступен.','cash')
                try:
                    quantity=exchange.estimate(PAY,asset,cents)
                except (ValueError,TypeError,OSError,ArithmeticError,AttributeError):
                    return alert('Нет оценки xRocket. Проверь доступность пары и минимальную сумму. Резерв не создан.','cash')
                sql('INSERT OR REPLACE INTO swap_preview VALUES(?,?,?,?,?)',(uid,cents,asset,quantity,now))
                return ask(f'Зарезервировать {money(cents)} USDT?\nОценка {quantity} {asset}. Итог по курсу xRocket в момент обмена администратором. Получатель Telegram ID {uid}.',f'cash:reserve:{cents}:{asset}')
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
                        if cents<250:
                            return alert('Минимальный вывод 2,50 USDT.','cash')
                        rows=[[btn('Подтвердить',arm(f'cash:reserve:{cents}:USDT'),'ok')]]
                        if cfg['swap']:
                            rows+=groups([btn(c,f'cash:quote:{cents}:{c}') for c in ASSETS if c!='USDT'],3)
                        return view(f'Вывод {money(cents)} USDT · Telegram ID {uid}\nПодтверди для получения USDT или выбери монету для расчёта.',rows)
                    if kind!='bet':
                        return alert('Проверь сумму пополнения.','cash')
                if op=='reserve':
                    asset=a[3]
                    if not 250<=cents<=cash:
                        return alert('Проверь баланс. Минимальный вывод 2,50 USDT.','cash')
                    if asset!='USDT':
                        preview=sql('SELECT * FROM swap_preview WHERE uid=? AND cents=? AND asset=?',(uid,cents,asset)).fetchone()
                        if not cfg['swap'] or asset not in ASSETS or not preview or now-preview['created']>60:
                            return alert('Запроси новую оценку обмена.','cash')
                    num=payments.reserve(db,uid,cents)
                    if asset!='USDT':
                        exchange.register(db,num,asset,preview['quantity'])
                        sql('DELETE FROM swap_preview WHERE uid=?',(uid,))
                    return view(f'Заявка №{num} · {money(cents)} USDT в резерве. Получение в {asset}. Решение появится в истории.')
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
                    return view(f'Оплата {price} {a[3]} · зачисление {money(cents)} USDT\nЗачисление после подтверждения xRocket.',[[dict(text='Оплатить в xRocket',url=link,style='success')],[btn('Изменить сумму','cash:fund:'+a[3])]])
                if not 1<=cents<=min(cash,cfg['limit']):
                    return alert('Проверь ставку и лимит.','cash')
                g,n,j=map(int,a[4:7] if op=='sum' else a[3:6])
                if not 0<=g<6 or not cfg[str(g)] or not 1<=n<=(3 if g==0 else 2) or j not in ORDER[g]:
                    return alert('Игра недоступна.','cash')
                label,k,win=options(g)[j]
                if not cfg['bets']:
                    return alert('Ставки приостановлены.')
                target=cfg.get(f'rtp{g}',0)
                factor=reports.odds(g,j,n,target)
                if op=='wager' and int(a[6])!=factor:
                    return alert('Коэффициент изменился. Выбери исход заново. Деньги не списаны.','cash:games')
                prize=cents*factor//100
                if op=='sum':
                    return ask(f'{GAMES[g][1]} · {label} · бросков {n}\nСтавка {money(cents)} USDT ×{factor/100:g}\nРасчётный RTP {reports.expected(g,j,n,target,cents):.2f}% при равновероятных исходах.\nВсе совпали → {money(prize)} USDT со ставкой. Иначе потеря ставки.',f'cash:wager:{cents}:{g}:{n}:{j}:{factor}')
                ref=secrets.token_hex(10)
                sql('INSERT INTO rounds_cash(ref,uid,cents,game,choice,n,prize) VALUES(?,?,?,?,?,?,?)',(ref,uid,cents,g,j,n,prize))
                sql('INSERT INTO saved_odds VALUES(?,?,?)',(ref,factor,target))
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
                actual=' / '.join(outcome(g,v) for v in values)
                if cfg['events'] and LINKS.get('EVENTS_CHAT_ID') and PAY.mode=='live':
                    sql('INSERT INTO announcements(body) VALUES(?)',(f'{GAMES[g][1]} · {label}\n{actual}\n'+('Совпадение' if paid else 'Без совпадения'),))
                return view(f"{label} · {actual}\nНачислено {money(paid)} USDT\nБаланс {money(payments.balance(db,uid))} USDT",[[btn('Сыграть ещё','cash:games')]])
            if op=='games':
                rows=groups([btn(name,f'cash:game:{i}:1',f'g{i}') for i,(e,name,_) in enumerate(GAMES) if cfg[str(i)]])
                return screen('Выбери игру',f'Баланс  {money(cash)} {unit}',rows,role='game')
            if op=='game':
                g,n=map(int,a[2:4])
                if not 0<=g<6 or not cfg[str(g)] or not 1<=n<=(3 if g==0 else 2):
                    return alert('Игра недоступна.')
                tabs=[btn(str(i+1) if f'g{i}' in ICONS else GAMES[i][1][:3],f'cash:game:{i}:1',f'g{i}',style='primary' if i==g else None) for i,(e,_,_) in enumerate(GAMES) if cfg[str(i)]]
                counts=[btn('1 бросок' if t==1 else f'{t} броска',f'cash:game:{g}:{t}',style='primary' if t==n else None) for t in range(1,4 if g==0 else 3)]
                opts=options(g)
                rows=[tabs,counts]
                picks=[btn(f"{opts[i][0]} ×{reports.odds(g,i,n,cfg.get('rtp'+str(g),0))/100:g}" ,f'cash:bet:{g}:{n}:{i}') for i in ORDER[g]]
                rows+=groups(picks[:4],2)+groups(picks[4:],3 if g==0 else 1 if g in (3,5) else 2)
                return screen(GAMES[g][1],'Выбери исход' if n==1 else 'Исход должен совпасть в каждом броске.',rows,'cash:games',f'g{g}')
            return alert('Открой меню заново.')
        if page=='admin':
            if uid not in ADMINS:
                return alert('Доступ закрыт.')
            op = a[1] if len(a)>1 else 'main'
            if op=='main':
                count=sql('SELECT count(*) FROM players').fetchone()[0]
                banned=sql('SELECT count(*) FROM bans').fetchone()[0]
                rounds=sql("SELECT count(*) FROM rounds_cash WHERE values_json IS NOT NULL AND values_json!='void'").fetchone()[0]
                return screen('Управление',f'Игроков  {count} · заблокировано {banned}\nРаундов  {rounds}',[
                    [btn('Игроки','admin:list:0'),btn('Найти по ID','admin:find')],
                    [btn('Настройки','admin:settings'),btn('Отчёты','admin:report:1')],
                    [btn('RTP и выплаты','admin:rtp:7'),btn('Финансы','admin:funds')],
                    [btn('Диагностика','admin:infra'),btn('Блокировки','admin:blocked')],
                    [btn('Журнал действий','admin:log')],
                    [btn('Заявки на вывод','cash:queue','money')] if PAY else [btn('Меню','home')]])
            if op in ('rtp','theory','factor','commit','funds','infra','coins','swaps','checks','credits','bonuses','invoices'):
                return reports.panel(db,a,cfg,uid,arm,screen,btn,groups,PAY,LINKS,ICONS)
            def audit(note):
                sql('INSERT INTO audit(actor,target,note) VALUES(?,?,?)',(uid,0,note))
            if op=='report':
                days=int(a[2])
                if days not in (1,7,30):
                    return alert('Проверь период.','admin')
                span=f'-{days} days'
                new=sql("SELECT count(*) FROM players WHERE joined>=datetime('now',?)",(span,)).fetchone()[0]
                stats=sql("SELECT game,count(*),sum(cents),sum(delta) FROM rounds_cash JOIN ledger ON ledger.ref='result:'||rounds_cash.ref WHERE rounds_cash.stamp>=datetime('now',?) GROUP BY game ORDER BY count(*) DESC",(span,)).fetchall()
                active=sql("SELECT count(DISTINCT uid) FROM rounds_cash WHERE values_json IS NOT NULL AND values_json!='void' AND stamp>=datetime('now',?)",(span,)).fetchone()[0]
                lines=[f'Новых игроков  {new} · играли  {active}',f'Раундов  {sum(r[1] for r in stats)}',f'Поставлено  {money(sum(r[2] for r in stats))} · начислено  {money(sum(r[3] for r in stats))} USDT','']
                lines += [f'{GAMES[r[0]][1]}  ·  {r[1]} раундов' for r in stats]
                return screen(f'Последние {days*24} ч','\n'.join(lines),[[btn(str(d)+' дн.',f'admin:report:{d}') for d in (1,7,30)]],'admin')
            if op=='settings':
                rows=[[btn(label+(' · вкл' if cfg[k] else ' · выкл'),f'admin:set:{k}:{1-cfg[k]}')] for k,label in switches.items()]
                rows.append([btn(f'Лимит ставки · {money(cfg["limit"])} USDT','admin:limit')])
                return screen('Управление игрой','Выбери параметр для изменения.',rows,'admin')
            if op=='limit':
                wait('admin:set:limit')
                return screen('Лимит ставки','Введи лимит в сотых USDT от 1 до 10000.',[],'admin:settings')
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
                people = sql('SELECT id FROM players ORDER BY joined DESC,id DESC LIMIT 9 OFFSET ?',(start,)).fetchall()
                rows = [[btn(f'{r[0]}  ·  {money(payments.balance(db,r[0]))} USDT',f'admin:user:{r[0]}')] for r in people[:8]]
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
                rows=[[btn('История',f'admin:history:{target}'),btn('Приглашённые',f'admin:friends:{target}')]]
                rows.append([btn('Пополнить баланс',f'admin:credit:{target}','money')])
                if target not in ADMINS:
                    rows.append([btn('Разблокировать' if blocked else 'Заблокировать',f'admin:{"allow" if blocked else "ban"}:{target}')])
                return screen(f'Игрок {target}',f"Баланс  {money(payments.balance(db,target))} USDT\nРегистрация  {person['joined'][:10]}\n"+('Заблокирован' if blocked else 'Активен'),rows,'admin')
            if op in ('credit','grant'):
                if not PAY:
                    return alert('Выбери рабочую или тестовую базу перед начислением.',card)
                if op=='credit' and len(a)==3:
                    wait(action)
                    return screen('Ручное начисление',f'ID {target} · {unit}\nВведи сумму от 0,01 до 999999,99.',[],card)
                value=int(a[3])
                if not 1<=value<=99999999:
                    return alert('Проверь сумму.',card)
                if op=='credit':
                    return screen('Начислить средства?',f'ID {target} · {money(value)} {unit}\nБаланс после операции {money(payments.balance(db,target)+value)}. Средства доступны для вывода. Перевода из xRocket нет.',[[btn('Начислить',arm(f'admin:grant:{target}:{value}'),'ok')]],card)
                if action!=p['nonce']:
                    return alert('Подтверждение устарело.',card)
                ref='credit:'+secrets.token_hex(14)
                sql('INSERT INTO credits(ref,actor,target,cents,memo) VALUES(?,?,?,?,?)',(ref,uid,target,value,'Вручную'))
                payments.post(db,target,value,'Ручное начисление',ref)
                sql('INSERT INTO audit(actor,target,note) VALUES(?,?,?)',(uid,target,'Начисление '+money(value)+' USDT'))
                return screen('Начислено',f'{money(value)} {unit} · ID {target}',[],card)
            if op=='history':
                events=sql('SELECT reason,delta FROM ledger WHERE uid=? ORDER BY id DESC LIMIT 12',(target,))
                return screen(f'Операции · {target}', '\n'.join(f"{r[0]}  {'+' if r[1]>=0 else '-'}{money(abs(r[1]))}" for r in events) or 'Нет операций.',[],card)
            labels={'ban':'Заблокировать','allow':'Разблокировать'}
            if op=='apply':
                if action!=p['nonce']:
                    return alert('Подтверждение устарело.','admin')
                kind=a[3]
            else:
                kind=op
            if kind not in labels or target in ADMINS:
                return alert('Действие недоступно.','admin')
            note=labels[kind]
            if op!='apply':
                token=arm(f'admin:apply:{target}:{kind}')
                return screen('Подтверждение',f'{note}\nИгрок {target}',[[btn('Подтвердить',token,'ok')]],card)
            if kind=='ban':
                sql('INSERT OR IGNORE INTO bans VALUES(?)',(target,))
                sql("UPDATE players SET nonce='',pending='' WHERE id=?",(target,))
            elif kind=='allow':
                sql('DELETE FROM bans WHERE uid=?',(target,))
            sql('INSERT INTO audit(actor,target,note) VALUES(?,?,?)',(uid,target,note))
            return screen('Выполнено',f'{note} · {target}',[],card)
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
        api('sendMessage',chat_id=uid,text='Pluma',reply_markup=dict(keyboard=keyboard,resize_keyboard=True,is_persistent=True))
    def roll(e):
        return api('sendDice',chat_id=uid,emoji=e)['dice']['value']
    try:
        result = handle(db,uid,user.get('first_name','Игрок'),action,update['update_id'],roll,bool(cb),user.get('is_premium') is True)
    except (ValueError,IndexError,KeyError,OverflowError):
        result = screen('Меню обновилось','Вернись на главный экран.',[])
    if not result:
        return
    body, markup = result
    params = dict(chat_id=uid,text=body,parse_mode='HTML',reply_markup=markup)
    if cb and not action.startswith(('spin:','cash:wager:')):
        try:
            api('editMessageText',message_id=msg['message_id'],**params)
            return
        except ApiError:
            pass
    api('sendMessage',**params)

def publish_events(path,channel):
    db=sqlite3.connect(path,timeout=50)
    while True:
        time.sleep(4)
        try:
            with db:
                row=db.execute('DELETE FROM announcements WHERE id=(SELECT min(id) FROM announcements) RETURNING body').fetchone()
            if row:
                api('sendMessage',chat_id=channel,text=row[0],disable_notification=True)
        except (ApiError,sqlite3.Error) as err:
            print('События',type(err).__name__)

def main():
    global TOKEN, NAME, ADMINS, PAY, PLAYERS, ASSETS
    from settings import config
    TOKEN,ADMINS,path,params=config(full=True)
    mode,key,ids,assets,links=params
    LINKS.update(links)
    if mode!='off':
        if mode not in ('live','testnet') or not key or not ADMINS:
            raise SystemExit('Проверь PAYMENT_MODE, XROCKET_API_KEY, ADMIN_ID.')
        PLAYERS=None if ids=='*' else {int(v) for v in ids.replace(',',' ').split()}
        ASSETS=tuple(c for c in ASSETS if c in assets.upper().replace(',',' ').split())
        if PLAYERS==set() or not ASSETS:
            raise SystemExit('Укажи CASH_USER_IDS и PAY_ASSETS.')
        PAY=payments.Pay(mode,key)
    for key_name in ('NEWS_URL','CHAT_URL','EVENTS_URL'):
        if not LINKS.get(key_name):
            print('Нет ссылки',key_name)
    if not ADMINS:
        print('Админка отключена. Укажи ADMIN_ID.')
    NAME = api('getMe')['username']
    load_icons()
    api('setMyCommands',commands=[dict(command=k,description=v) for k,v in [('menu','Меню'),('play','Играть'),('balance','Баланс')]])
    db = database(path)
    if PAY:
        payments.init(db,mode)
        if mode=='live' and LINKS.get('EVENTS_CHAT_ID'):
            threading.Thread(target=publish_events,args=(path,LINKS['EVENTS_CHAT_ID']),daemon=True).start()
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
