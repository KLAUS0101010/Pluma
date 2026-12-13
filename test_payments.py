import unittest
import tempfile
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
from pathlib import Path
import payments as p
import bot
from test_bot import key

class Wallet(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path=Path(folder.name)/'test.db'
        self.db=bot.database(self.path)
        self.addCleanup(self.db.close)
        p.init(self.db,'testnet')
        self.pay=p.Pay('testnet','none')
        swap=patch.multiple(bot,PAY=self.pay,PLAYERS={2},ADMINS={1,3})
        swap.start()
        self.addCleanup(swap.stop)
        self.i=0
    def act(self,action,uid=2,roll=lambda e:1):
        self.i+=1
        return bot.handle(self.db,uid,'A',action,self.i,roll,action.startswith('cash'))
    def confirm(self,result,uid=2):
        return self.act(key(result,'Подтвердить'),uid)
    def credit(self):
        self.act('cash:fund:BTC')
        with patch.object(p,'quote',return_value='0.0001'):
            ask=self.act('5.75')
        def create(ref,cents,asset):
            self.obj=dict(id='inv_123',priceAmount='0.0001',priceCurrency='BTC',clientInvoiceId=ref,
                payCurrencies=['BTC'],status='active',links=dict(telegramBotLink='https://t.me/xRocket?start=inv_123'))
            return self.obj
        with patch.object(self.pay,'create',side_effect=create):
            self.assertIn('Оплатить',str(self.confirm(ask)))
        ref=self.obj['clientInvoiceId']
        for bad in [{},{'status':'paid','priceAmount':'1'},{'status':'paid','priceCurrency':'USDT'},
                    {'status':'paid','id':'other'},{'status':'paid','payCurrencies':['USDT']}]:
            self.assertIsNone(p.reconcile(self.db,ref,self.obj|bad))
        self.assertEqual(p.balance(self.db,2),0)
        self.obj['status']='paid'
        self.assertEqual(p.reconcile(self.db,ref,self.obj),(2,575))
        self.assertIsNone(p.reconcile(self.db,ref,self.obj))
        self.assertEqual(p.balance(self.db,2),575)
    def test_credit(self):
        self.credit()
    def test_reject(self):
        self.credit()
        self.act('cash:withdraw')
        ask=self.act('2,50')
        self.confirm(ask)
        self.confirm(ask)
        self.assertEqual(p.balance(self.db,2),325)
        self.act('cash:take:1',1)
        ask=self.act('cash:reject:1',1)
        self.confirm(ask,1)
        self.confirm(ask,1)
        self.assertEqual(p.balance(self.db,2),575)
    def test_manual(self):
        self.credit()
        self.act('cash:withdraw')
        self.confirm(self.act('3'))
        self.act('cash:take:1',1)
        self.act('cash:take:1',3)
        self.act('cash:proof:1',1)
        self.confirm(self.act('payment_123',1),1)
        self.assertEqual(self.db.execute('select receipt from payouts').fetchone()[0],'payment_123')
        self.assertEqual(p.balance(self.db,2),275)
        self.assertFalse(p.decide(self.db,1,1,'refund'))
    def test_race(self):
        self.credit()
        self.act('cash:withdraw')
        self.confirm(self.act('5'))
        def take(uid):
            db=bot.database(self.path)
            try:
                with db:
                    return p.decide(db,1,uid,'take')
            finally:
                db.close()
        with ThreadPoolExecutor(2) as pool:
            self.assertEqual(sum(pool.map(take,[1,3])),1)
    def test_real_round(self):
        self.credit()
        self.act('cash:bet:0:1:0')
        ask=self.act('0.10')
        self.confirm(ask)
        self.confirm(ask)
        self.assertEqual(p.balance(self.db,2),625)
        self.act('cash:bet:0:1:1')
        self.confirm(self.act('0.25'))
        self.assertEqual(p.balance(self.db,2),600)
    def test_failure(self):
        self.credit()
        self.act('cash:bet:0:1:0')
        ask=self.act('1')
        def fail(_):
            raise bot.ApiError()
        self.act(key(ask,'Подтвердить'),roll=fail)
        self.assertEqual(p.balance(self.db,2),475)
        ref=self.db.execute('SELECT ref FROM rounds_cash').fetchone()[0]
        self.confirm(self.act('cash:void:'+ref,1),1)
        self.assertEqual(p.balance(self.db,2),575)
    def test_isolation(self):
        self.assertRaises(SystemExit,p.init,self.db,'live')
        self.assertIn('недоступен',self.act('/cash',4)[0])
        self.assertIn('Доступ закрыт',self.act('cash:queue')[0])
        self.assertEqual(p.balance(self.db,2),0)
        self.act('cash:withdraw')
        self.assertIn('баланс',self.act('1')[0])
    def test_price(self):
        from io import BytesIO
        with patch('urllib.request.build_opener') as opener:
            opener.return_value.open.return_value=BytesIO(b'{"symbol":"BTCUSDT","price":"60000.00"}')
            self.assertEqual(p.quote(100,'BTC'),'0.00001667')
            self.assertEqual(p.quote(100,'USDT'),'1.00')
    def test_http_shape(self):
        with patch.object(self.pay,'request',return_value={}) as mock:
            self.pay.create('id','0.0001','BTC')
            _,fields=mock.call_args.args
            self.assertEqual(fields['payCurrencies'],[fields['priceCurrency']])
            self.assertEqual(fields['priceAmount'],'0.0001')
