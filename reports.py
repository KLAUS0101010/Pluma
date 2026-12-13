"""Owner reports. Only closed rounds with a recorded settlement count towards RTP."""
from games import GAMES,ORDER,options,multiplier
from payments import fmt
import html
import sqlite3

def odds(g,j,n,target):
    _,k,win=options(g)[j]
    size=GAMES[g][2]
    hits=sum(win(i) for i in range(1,size+1))
    if target==0:
        return multiplier(k,n)
    if not 90<=target<=100:
        raise ValueError
    return (target*size**n)//(hits**n)

def expected(g,j,n,target,cents=100):
    size=GAMES[g][2]
    win=options(g)[j][2]
    probability=(sum(win(i) for i in range(1,size+1))/size)**n
    return probability*(odds(g,j,n,target)*cents//100)/cents*100

def aggregate(db,days):
    return db.execute("""SELECT r.game,count(*),sum(r.cents),sum(l.delta),sum(l.delta>0)
      FROM rounds_cash r JOIN ledger l ON l.ref='result:'||r.ref AND l.uid=r.uid
      WHERE r.values_json IS NOT NULL AND r.values_json!='void'
      AND (?=0 OR r.stamp>=datetime('now',?)) GROUP BY r.game ORDER BY r.game""",
      (days,f'-{days} days')).fetchall()

def summary(db,days):
    stats=aggregate(db,days)
    stake=sum(s[2] for s in stats)
    paid=sum(s[3] for s in stats)
    if not stake:
        return 'Нет завершённых раундов за период.'
    lines=[f'Фактический RTP  <b>{paid*100/stake:.2f}%</b>',f'Раунды  {sum(s[1] for s in stats)}',
           f'Оборот  {fmt(stake)} USDT',f'Выплаты по играм  {fmt(paid)} USDT',
           f'Разница до расходов  {(stake-paid)/100:+.2f} USDT','']
    for game,count,total,result,hits in stats:
        lines.append(f'{GAMES[game][1]}  ·  {result*100/total:.2f}%  ·  {hits}/{count} совпадений')
    return '\n'.join(lines)

def financial(db):
    q=db.execute
    lines=['С начала учёта · USDT']
    for label,pat in [('Пополнения','in:'),('Ручные начисления','credit:'),('Бонусы 777','spin:'),
                      ('Приглашения','ref:'),('Возвраты игр','void:')]:
        count,total=q('SELECT count(*),coalesce(sum(delta),0) FROM ledger WHERE ref LIKE ?',(pat+'%',)).fetchone()
        lines.append(f'{label}  {fmt(total)} · {count} оп.')
    for label,where in [('В резерве',"state IN ('waiting','held')"),('Выведено',"state='paid'"),('Возвращено',"state='refund'")]:
        total=q('SELECT coalesce(sum(cents),0) FROM payouts WHERE '+where).fetchone()[0]
        lines.append(f'{label}  {fmt(total)}')
    lines.append('На балансах  '+fmt(q('SELECT coalesce(sum(delta),0) FROM ledger').fetchone()[0]))
    return '\n'.join(lines)

def checks(db):
    tests=[
      ('Отрицательные балансы','SELECT count(*) FROM (SELECT uid FROM ledger GROUP BY uid HAVING sum(delta)<0)'),
      ('Счета без зачисления',"""SELECT count(*) FROM bills b WHERE state='paid' AND NOT EXISTS
         (SELECT 1 FROM ledger l WHERE l.ref='in:'||b.remote AND l.uid=b.uid AND l.delta=b.cents)"""),
      ('Резерв без записи',"""SELECT count(*) FROM payouts p WHERE NOT EXISTS
         (SELECT 1 FROM ledger l WHERE l.ref='out:'||p.id AND l.uid=p.uid AND l.delta=-p.cents)"""),
      ('Раунды без расчёта',"SELECT count(*) FROM rounds_cash WHERE values_json IS NULL"),
      ('Обмен на проверке',"SELECT count(*) FROM swaps WHERE state IN ('checking','paused','failed')"),
      ('Долго в очереди',"SELECT count(*) FROM payouts WHERE state IN ('held','waiting') AND stamp<datetime('now','-24 hours')")]
    return '\n'.join(f'{name}  {db.execute(sql).fetchone()[0]}' for name,sql in tests)

def panel(db,a,cfg,uid,arm,screen,btn,groups,pay,links,icons):
    op=a[1]
    sql=db.execute
    def page(title,body,rows=None,back='admin'):
        return screen(title,body,rows or [],back)
    if op=='rtp':
        days=int(a[2])
        if days not in (0,1,7,30):
            raise ValueError
        periods=[btn(str(d)+' дн.' if d else 'Все',f'admin:rtp:{d}',style='primary' if d==days else None) for d in (1,7,30,0)]
        return page('RTP · '+(f'{days} дн.' if days else 'всё время'),summary(db,days),[periods]+groups([btn(name,f'admin:theory:{i}:1') for i,(_,name,_) in enumerate(GAMES)]))
    if op in ('theory','factor','commit'):
        g=int(a[2])
        if not 0<=g<len(GAMES):
            raise ValueError
        title=GAMES[g][1]
        field=f'rtp{g}'
        old=cfg.get(field,0)
        if op=='theory':
            n=int(a[3])
            if not 1<=n<=(3 if g==0 else 2):
                raise ValueError
            lines=['Расчёт для 1 USDT при равновероятных исходах.','Цель '+(str(old)+'%' if old else 'по таблице')]
            for j in ORDER[g]:
                lines.append(f'{options(g)[j][0]} ×{odds(g,j,n,old)/100:g} · {expected(g,j,n,old):.2f}%')
            return page(title,'\n'.join(lines),[[btn(f'Бросков {i}',f'admin:theory:{g}:{i}') for i in range(1,4 if g==0 else 3)],
                 [btn('Условия выплат',f'admin:factor:{g}')]],'admin:rtp:0')
        if op=='factor' and len(a)==3:
            return page(title,'Общая таблица для всех игроков. Меняются коэффициенты будущих ставок. Исход определяет Telegram.',
                groups([btn(str(v)+'%' if v else 'Исходная',f'admin:factor:{g}:{v}') for v in (0,90,92,95,96,97,98,99,100)],3),f'admin:theory:{g}:1')
        v=int(a[3])
        if v not in (0,90,92,95,96,97,98,99,100):
            raise ValueError
        note=f'{title} · RTP '+(str(v)+'%' if v else 'исходная таблица')
        if op=='factor':
            sample='\n'.join(f'{options(g)[j][0]} ×{odds(g,j,1,v)/100:g}' for j in ORDER[g])
            return page('Подтвердить изменение',note+'\nОдин бросок\n'+sample,[[btn('Применить',arm(f'admin:commit:{g}:{v}:{old}'))]],f'admin:factor:{g}')
        if int(a[4])!=old:
            return page(title,'Условия уже изменились.')
        sql('INSERT OR REPLACE INTO prefs VALUES(?,?)',(field,v))
        sql('INSERT INTO audit(actor,target,note) VALUES(?,0,?)',(uid,note))
        return page('Сохранено',note,back=f'admin:theory:{g}:1')
    if op=='funds':
        return page('Финансы',financial(db),[[btn('Счета','admin:invoices'),btn('Обмены','admin:swaps')],
            [btn('Начисления','admin:credits'),btn('Сверка','admin:checks')],[btn('Бонусы','admin:bonuses'),btn('По валютам','admin:coins')]])
    if op=='checks':
        return page('Сверка записей',checks(db),back='admin:funds')
    if op=='infra':
        count=sql('select count(*) from announcements').fetchone()[0]
        data=[f'Платежи  {pay.mode if pay else "off"}',f'SQLite  {sqlite3.sqlite_version}',f'Ролей эмодзи  {len(icons)}',f'Событий в очереди  {count}']
        for k in ('NEWS_URL','EVENTS_URL','CHAT_URL','EVENTS_CHAT_ID'):
            data.append(k+'  '+('задано' if links.get(k) else 'пусто'))
        return page('Диагностика','\n'.join(data),[[btn('Сверка журнала','admin:checks')]])
    if op=='bonuses':
        count,wins=sql('SELECT count(*),coalesce(sum(result=64),0) FROM spin_log').fetchone()
        rest=sql('SELECT coalesce(sum(remainder),0) FROM carry').fetchone()[0]
        return page('Бонусы',f'С обновления · спинов {count} · 777 выпало {wins}\nДоли реферальных начислений  {rest/10000:.4f} USDT',back='admin:funds')
    data={
      'invoices':('Последние счета','SELECT uid,asset,cents,state FROM bills ORDER BY rowid DESC LIMIT 20'),
      'coins':('Счета по валютам',"SELECT asset,count(*),sum(cents),'paid' FROM bills WHERE state='paid' GROUP BY asset"),
      'credits':('Начисления','SELECT actor,target,cents,memo FROM credits ORDER BY rowid DESC LIMIT 20'),
      'swaps':('Обмены','SELECT num,asset,cents,s.state FROM swaps s JOIN payouts p ON p.id=s.num ORDER BY num DESC LIMIT 20')
    }
    if op in data:
        title,query=data[op]
        lines=[f'{r[0]} · {r[1]} · {fmt(r[2])} USDT · {html.escape(r[3])}' for r in sql(query)]
        buttons=groups([btn(f'№{r[0]}',f'cash:item:{r[0]}') for r in sql(query)],4) if op=='swaps' else []
        return page(title,'\n'.join(lines) or 'Записей пока нет.',buttons,'admin:funds')
