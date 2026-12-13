import unittest
from unittest.mock import patch
import bot

def key(result, label):
    return next(b['callback_data'] for row in result[1]['inline_keyboard'] for b in row if b['text']==label)
import games, payments, settings
import tempfile
from pathlib import Path

class Menu(unittest.TestCase):
    def setUp(self):
        self.db=bot.database(':memory:')
        self.addCleanup(self.db.close)
        self.num=0
        f=patch.multiple(bot,PAY=payments.Pay('testnet','fake'),PLAYERS=None,ADMINS={1},
            LINKS={k:'https://t.me/'+k for k in ['NEWS_URL','EVENTS_URL','CHAT_URL']})
        f.start()
        self.addCleanup(f.stop)
    def act(self,s,uid=2,v=1,premium=True):
        self.num+=1
        return bot.handle(self.db,uid,'A',s,self.num,lambda e:v,not s.startswith('/') and s not in ('Играть','Баланс','Меню'),premium)
    def test_menu(self):
        home=self.act('/start')
        self.assertEqual(sum('url' in b for row in home[1]['inline_keyboard'] for b in row),3)
        self.assertNotIn('фиш',str(home))
        self.assertIn('Пополнить',str(self.act('Баланс')))
        self.assertIn('Дартс',str(self.act('Играть')))
        self.assertIn('Операции',str(self.act('profile')))
        self.assertIn('Доступ закрыт',self.act('/admin')[0])
    def test_modes(self):
        with patch.object(bot,'PAY',None):
            self.assertIn('отключён',self.act('Баланс')[0])
            self.assertNotIn('Крутить',str(self.act('bonus')))
    def test_spins(self):
        for v in range(1,65):
            uid=100+v
            action=key(self.act('bonus',uid),'Крутить')
            self.act(action,uid,v)
            self.act(action,uid,64)
            self.assertEqual(payments.balance(self.db,uid),50 if v==64 else 0)
            self.assertNotIn('Крутить',str(self.act('bonus',uid)))
    def test_premium(self):
        self.assertNotIn('Крутить',str(self.act('bonus',premium=False)))
        k=key(self.act('bonus'),'Крутить')
        self.act(k,v=64,premium=False)
        self.assertEqual(payments.balance(self.db,2),0)
        self.assertIn('Крутить',str(self.act('bonus')))
    def test_callback_premium(self):
        k=key(self.act('bonus'),'Крутить')
        cb={'message':{'message_id':1,'chat':{'type':'private','id':2}},'id':'xyz','data':k,'from':{'id':2}}
        with patch.object(bot,'api',return_value={'dice':{'value':64}}) as fake:
            bot.process(self.db,{'callback_query':cb,'update_id':77})
            self.assertFalse(any(c.args[0]=='sendDice' for c in fake.call_args_list))
    def test_options(self):
        for g,(_,_,maxval) in enumerate(games.GAMES):
            result=self.act(f'cash:game:{g}:1')
            self.assertNotIn('Значение',str(result))
            self.assertNotIn('Условие',str(result))
            for j in games.ORDER[g]:
                label,k,judge=games.options(g)[j]
                self.assertIn(label,str(result))
                self.assertTrue(any(judge(v) for v in range(1,maxval+1)))
                self.assertIn(label,self.act(f'cash:bet:{g}:1:{j}')[0])
        self.assertEqual(games.outcome(5,64),'7️⃣ 7️⃣ 7️⃣')
        self.assertEqual(games.multiplier(2.66,2),707)
    def test_reference(self):
        self.act('/start',9)
        self.act('/start i9',2)
        self.act('/start i1',2)
        for i in range(2):
            ref=str(i)
            with self.db:
                self.db.execute("INSERT INTO bills(ref,uid,cents,asset,price) VALUES(?,2,175,'USDT','1.75')",(ref,))
            data=dict(id=ref,clientInvoiceId=ref,status='partially_paid',priceAmount='1.75',priceCurrency='USDT',payCurrencies=['USDT'])
            payments.reconcile(self.db,ref,data)
            self.assertEqual(payments.balance(self.db,9),i)
            data['status']='paid'
            payments.reconcile(self.db,ref,data)
            payments.reconcile(self.db,ref,data)
        self.assertEqual(payments.balance(self.db,9),3)
        self.assertEqual(payments.balance(self.db,2),350)
        self.assertIn('0.03',self.act('invite',9)[0])
    def test_vip(self):
        for i,(amt,values) in enumerate([(7000,None),(6000,'void'),(9999,'[1]'),(1,'[3]')]):
            with self.db:
                self.db.execute("INSERT INTO rounds_cash(ref,uid,cents,values_json) VALUES(?,2,?,?)",(str(i),amt,values))
            self.assertEqual('VIP активен' in self.act('vip')[0],i==3)
    def test_admin(self):
        self.act('/start')
        for s in ('/admin','admin:list:0','admin:settings','admin:report:7','admin:history:2','admin:blocked','admin:log','cash:queue'):
            self.assertTrue(self.act(s,1))
        k=key(self.act('admin:ban:2',1),'Подтвердить')
        self.act(k,1)
        self.assertIn('заблокирован',self.act('/start')[0])
        self.act(key(self.act('admin:allow:2',1),'Подтвердить'),1)
        self.assertIn('Pluma',self.act('/start')[0])
    def test_env(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)
            (path/'.env').write_text('ADMIN_ID=1\nNEWS_URL=@mynews\nBOT_TOKEN=mock')
            cfg=settings.config(path,{'CASH_USER_IDS':'*'},full=True)
            self.assertEqual(cfg[3][4]['NEWS_URL'],'https://t.me/mynews')
            self.assertEqual(cfg[3][2],'*')
    def test_limits(self):
        for k in ('bonus','refs','0'):
            self.act(key(self.act('admin:set:'+k+':0',1),'Применить'),1)
        self.assertIn('отключены',self.act('bonus')[0])
        self.assertIn('отключены',self.act('invite')[0])
        self.assertIn('недоступна',self.act('cash:game:0:1')[0])
    def test_full_rounds(self):
        self.act('/start')
        with self.db:
            self.db.execute("INSERT INTO ledger(uid,delta,reason,ref) VALUES(2,50000,'sample','sample')")
        for g in range(6):
            for j in games.ORDER[g]:
                label,k,win=games.options(g)[j]
                v=next(i for i in range(1,games.GAMES[g][2]+1) if win(i))
                self.act(f'cash:bet:{g}:1:{j}')
                self.num+=1
                ok=bot.handle(self.db,2,'A','1.00',self.num,None)
                old=payments.balance(self.db,2)
                self.act(key(ok,'Подтвердить'),v=v)
                self.assertEqual(payments.balance(self.db,2),old-100+games.multiplier(k,1))
        self.assertIn('Поставлено',self.act('admin:report:1',1)[0])
    def test_event(self):
        self.act('/start')
        with self.db:
            self.db.execute("INSERT INTO ledger(uid,delta,reason,ref) VALUES(2,50000,'sample','sample')")
        with patch.object(bot.PAY,'mode','live'),patch.dict(bot.LINKS,EVENTS_CHAT_ID='@sample'):
            self.act('cash:bet:0:1:0')
            self.num+=1
            confirm=bot.handle(self.db,2,'A','1.00',self.num,None)
            self.act(key(confirm,'Подтвердить'))
            self.assertIn('Кубик',self.db.execute('SELECT body FROM announcements').fetchone()[0])
