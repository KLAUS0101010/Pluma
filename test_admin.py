import unittest
from unittest.mock import patch
from test_bot import key
import bot, payments, reports, exchange

class Suite(unittest.TestCase):
    def setUp(self):
        self.db=bot.database(':memory:')
        self.addCleanup(self.db.close)
        self.pay=payments.Pay('testnet','')
        mock=patch.multiple(bot,PAY=self.pay,ADMINS={1,3},PLAYERS=None)
        mock.start()
        self.addCleanup(mock.stop)
        self.i=0
        self.act('/start')
    def act(self,s,u=2):
        self.i+=1
        return bot.handle(self.db,u,'Test',s,self.i,lambda e:1,not s.startswith('/') and ':' in s or s=='admin')
    def bal(self):
        return payments.balance(self.db,2)
    def grant(self):
        self.act('admin:credit:2',1)
        k=key(self.act('12,50',1),'Начислить')
        self.assertIn('устарело',self.act(k,3)[0])
        self.act(k,1)
        self.act(k,1)
        self.assertEqual(self.bal(),1250)
    def test_credit(self):
        self.assertIn('Доступ закрыт',self.act('admin:credit:2')[0])
        self.grant()
        self.assertEqual(self.db.execute('SELECT count(*) FROM credits').fetchone()[0],1)
        self.assertIn('Начисление',self.act('admin:log',1)[0])
        self.assertEqual(self.db.execute('select count(*) from bills').fetchone()[0],0)
    def test_minimum(self):
        self.grant()
        self.act('cash:withdraw')
        self.assertIn('2,50',self.act('2.49')[0])
        with self.assertRaises(ValueError):
            payments.reserve(self.db,2,249)
        self.act('cash:withdraw')
        self.act(key(self.act('2.50'),'Подтвердить'))
        self.assertEqual(self.bal(),1000)
    def foreign(self):
        self.grant()
        self.act('cash:withdraw')
        select=self.act('2.5')
        with patch.object(self.pay,'request',return_value={'toAmount':'0.000035'}) as m:
            quote=self.act(key(select,'BTC'))
            self.assertEqual(m.call_args.args[0],'swap/estimate')
        self.act(key(quote,'Подтвердить'))
        self.act('cash:take:1',1)
        self.client=self.db.execute('select client from swaps').fetchone()[0]
        self.data=dict(id='125',clientOrderId=self.client,fromAsset='USDT',toAsset='BTC',fromAmount='2.5',toAmount='0.000034',status='completed')
    def convert(self):
        return self.act(key(self.act('cash:swap:1',1),'Подтвердить'),1)
    def test_swap(self):
        self.foreign()
        with patch.object(self.pay,'request',return_value=self.data) as req:
            self.convert()
            self.assertEqual(req.call_args.args[1],dict(amount='2.50',fromAsset='USDT',toAsset='BTC',clientOrderId=self.client))
            self.assertIn('0.000034 BTC',self.act('cash:item:1',1)[0])
            self.assertFalse(payments.decide(self.db,1,1,'refund'))
            self.assertTrue(payments.decide(self.db,1,1,'paid','proof_123'))
            self.assertEqual(self.bal(),1000)
    def test_pending(self):
        self.foreign()
        with patch.object(self.pay,'request',side_effect=[self.data|{'status':'failed'},self.data|{'status':'cancelled'}]) as req:
            self.convert()
            self.assertFalse(payments.decide(self.db,1,1,'refund'))
            self.assertFalse(payments.decide(self.db,1,1,'paid','proof_123'))
            self.act('cash:refresh:1',1)
            self.assertEqual(req.call_args.args[0],'swap/125')
            with self.db:
                self.assertTrue(payments.decide(self.db,1,1,'refund'))
            self.assertEqual(self.bal(),1250)
    def test_timeout(self):
        self.foreign()
        with patch.object(self.pay,'request',side_effect=[TimeoutError(),[self.data]]) as req:
            self.convert()
            self.convert()
            self.assertEqual(req.call_count,1)
            self.assertFalse(payments.decide(self.db,1,1,'refund'))
            self.act('cash:refresh:1',1)
            self.assertEqual(req.call_args.args[0],'swaps')
            self.assertIn('0.000034 BTC',self.act('cash:item:1',1)[0])
    def test_wrong_order(self):
        self.foreign()
        with patch.object(self.pay,'request',return_value=self.data|{'toAsset':'ETH'}):
            self.convert()
        self.assertFalse(payments.decide(self.db,1,1,'paid','proof_123'))
    def test_rtp(self):
        self.grant()
        self.act('cash:bet:0:1:0')
        k=key(self.act('1'),'Подтвердить')
        self.act(key(self.act('admin:factor:0:95',1),'Применить'),1)
        self.assertIn('изменился',self.act(k)[0])
        self.assertEqual(self.bal(),1250)
        self.act('cash:bet:0:1:0')
        self.act(key(self.act('1'),'Подтвердить'))
        self.assertEqual(self.bal(),1720)
        self.assertIn('570.00%',reports.summary(self.db,1))
        self.assertEqual(reports.expected(0,0,1,95),95)
    def test_reports(self):
        self.grant()
        for op in ('funds','checks','credits','swaps','coins','infra','bonuses','invoices','rtp:1','theory:5:2','factor:4'):
            self.assertIn('Доступ закрыт',self.act('admin:'+op)[0])
            self.assertIn('inline_keyboard',self.act('admin:'+op,1)[1])
    def test_animated(self):
        with patch.object(bot,'ICONS',{}),patch.object(bot,'api',return_value={'stickers':[
            {'emoji':'🎲','custom_emoji_id':'123'}, {'emoji':'🎰','is_animated':True,'custom_emoji_id':'456'}]}):
            bot.load_icons()
            self.assertNotIn('g0',bot.ICONS)
            self.assertIn('456',bot.icon('g5'))
            self.assertEqual(bot.icon('g0'),'')
            self.assertNotIn('🎲',str(self.act('cash:games')[1]))
    def test_find_by_id(self):
        self.foreign()
        with patch.object(self.pay,'request',side_effect=[TimeoutError(),self.data]) as request:
            self.convert()
            self.act('cash:locate:1',1)
            self.act('125',1)
            self.assertEqual(request.call_args.args[0],'swap/125')
            self.assertIn('0.000034 BTC',self.act('cash:item:1',1)[0])
    def test_all_odds(self):
        for g in range(6):
            for j in reports.ORDER[g]:
                for n in range(1,4 if g==0 else 3):
                    for t in (90,92,95,96,97,98,99,100):
                        self.assertLessEqual(reports.expected(g,j,n,t),t+1e-8)
                        self.assertGreater(reports.odds(g,j,n,t),100)
    def test_deposit_pause(self):
        self.act(key(self.act('admin:set:deposits:0',1),'Применить'),1)
        self.assertIn('приостановлены',self.act('cash:deposit')[0])
        self.assertIn('Введи',self.act('cash:withdraw')[0])
