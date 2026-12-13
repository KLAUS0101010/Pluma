import unittest
from unittest.mock import patch
import bot

def key(result, label):
    return next(b['callback_data'] for row in result[1]['inline_keyboard'] for b in row if b['text']==label)

class Tests(unittest.TestCase):
    def setUp(self):
        bot.ADMINS = {1}
        self.addCleanup(bot.ADMINS.clear)
        self.db = bot.database(':memory:')
        self.i = 0
        self.act('/start')
    def tearDown(self):
        self.db.close()
    def act(self, action, uid=1, roll=lambda e:1):
        self.i+=1
        return bot.handle(self.db,uid,'<player>',action,self.i,roll,not action.startswith('/'))
    def bal(self):
        return self.db.execute('select balance from players where id=1').fetchone()[0]
    def test_all_games(self):
        for i,(_,_,size) in enumerate(bot.GAMES):
            self.act('game:%s:1'%i)
            for j,(_,_,judge) in enumerate(bot.options(i)):
                v = next(x for x in range(1,size+1) if judge(x))
                self.act(key(self.act(f'pick:{i}:1:{j}'),'Сыграть'),roll=lambda e:v)
        self.assertEqual(self.db.execute('select rounds from players').fetchone()[0],sum(len(bot.options(g)) for g in range(6)))
    def test_series(self):
        k = key(self.act('pick:0:3:0'),'Сыграть')
        vals = iter([1,1,2])
        self.act(k,roll=lambda e:next(vals))
        self.assertEqual(self.bal(),990)
        self.act(k)
        self.assertEqual(self.bal(),990)
    def test_failure(self):
        k = key(self.act('pick:0:2:0'),'Сыграть')
        with self.assertRaises(bot.ApiError):
            self.act(k,roll=lambda e:0)
        self.assertEqual(self.bal(),1000)
    def test_bonus(self):
        self.act('claim')
        self.act('claim')
        self.assertEqual(self.db.execute('select spins from players').fetchone()[0],2)
        self.act(key(self.act('bonus'),'Крутить'),roll=lambda e:64)
        self.assertEqual(self.bal(),2000)
    def test_topup(self):
        k = key(self.act('amount:in:BTC:250'),'Пополнить')
        self.act(k)
        self.act(k)
        self.assertEqual(self.bal(),1250)
    def test_holds(self):
        k = key(self.act('amount:out:1:500'),'Списать')
        result = self.act(k)
        self.assertEqual(self.bal(),500)
        self.act('undo:1',2)
        self.assertEqual(self.bal(),500)
        self.act('bank')
        self.act(key(result,'Отменить'))
        self.act('undo:1')
        self.assertEqual(self.bal(),1000)
        self.act(key(self.act('amount:out:1:500'),'Списать'))
        self.act('finish:2')
        self.act('undo:2')
        self.assertEqual(self.bal(),500)
    def test_check(self):
        self.act(key(self.act('amount:check:0:100'),'Создать чек'))
        code = self.db.execute('select code from tickets').fetchone()[0]
        for u in (1,2,3):
            self.act('/start c'+code,u)
        self.assertEqual([r[0] for r in self.db.execute('select balance from players order by id')],[900,1100,1000])
    def test_slot(self):
        counts = [sum(f(v) for v in range(1,65)) for _,_,f in bot.options(5)]
        self.assertEqual(counts,[1,1,1,1,4,24,9])
    def test_packs(self):
        with patch.object(bot,'api',side_effect=lambda m,name:dict(stickers=[dict(custom_emoji_id=str(bot.PACKS.index(name)+1),emoji='⭐')])):
            bot.load_icons()
            result = str(self.act('home'))
            for i in range(1,6):
                self.assertTrue(f'emoji-id="{i}"' in result or f"'icon_custom_emoji_id': '{i}'" in result)
            self.assertIn('&lt;player&gt;',result)
            bot.ICONS.clear()
    def test_duplicate(self):
        self.assertIsNone(bot.handle(self.db,1,'A','/start',self.i,None))
    def test_invite(self):
        self.act('/start i1',2)
        self.act('/start i1',2)
        self.assertEqual(self.db.execute('select spins from players where id=1').fetchone()[0],3)
    def test_input(self):
        self.act('stake')
        bot.handle(self.db,1,'A','150',555,None)
        self.assertIn('150',self.act('play')[0])
        self.assertIn('Проверь',self.act('amount:out:1:5000')[0])

    def test_access(self):
        self.assertNotIn('Администрирование',str(self.act('home',2)))
        for action in ['/admin','admin:list:0','admin:add:2:100','admin:log']:
            self.assertIn('закрыт',self.act(action,2)[0])
        for action in ['in','amount:in:BTC:10','amount:in:1:10']:
            self.assertIn('недоступен',self.act(action,2)[0])

    def test_admin_updates(self):
        self.act('home',2)
        self.act('admin:find')
        result=bot.handle(self.db,1,'A','2',101,None)
        self.assertIn('Игрок 2',result[0])
        for kind,qty in [('add',250),('sub',150)]:
            k=key(self.act(f'admin:{kind}:2:{qty}'),'Подтвердить')
            self.act(k)
            self.act(k)
        self.assertEqual(self.db.execute('select balance from players where id=2').fetchone()[0],1100)
        self.assertEqual(self.db.execute('select count(*) from audit').fetchone()[0],2)
        self.assertIn('Проверь',self.act('admin:sub:2:1101')[0])

    def test_bans(self):
        self.act('home',2)
        for op in ['ban','allow']:
            self.act(key(self.act('admin:'+op+':2'),'Подтвердить'))
            self.assertEqual('заблокирован' in self.act('play',2)[0],op=='ban')
        self.assertIn('недоступно',self.act('admin:ban:1')[0])

    def test_methods(self):
        row=self.act('in')[1]['inline_keyboard'][0]
        self.assertEqual([b['text'] for b in row],['xRocket','Stars'])
        menu=self.act('coins:in')
        for coin in ('USDT','GRAM','BTC','ETH','BNB','SOL','USDC'):
            self.assertIn('xRocket · '+coin,self.act(key(menu,coin))[0])
        self.assertNotIn('TRX',str(menu))
        for old in ['nets:in','amount:in:5','amount:in:2','amount:in:3']:
            self.assertIn('недоступен',self.act(old)[0])

    def test_admin_long_id(self):
        uid=12345678901
        self.act('home',uid)
        self.act('admin:find')
        self.assertIn(str(uid),bot.handle(self.db,1,'A',str(uid),777,None)[0])
        k=key(self.act(f'admin:add:{uid}:100000'),'Подтвердить')
        self.assertLessEqual(len(k.encode()),64)
        self.assertIn('закрыт',self.act(k,uid)[0])

    def setting(self,k,v):
        self.act(key(self.act(f'admin:set:{k}:{v}'),'Применить'))

    def test_env(self):
        from settings import config
        from pathlib import Path
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            (root/'.env').write_text('BOT_TOKEN="local"\nADMIN_IDS=4,5\nDB_PATH=data/test.db')
            self.assertEqual(config(root,{}),('local',{4,5},root/'data/test.db'))
            self.assertEqual(config(root,{'BOT_TOKEN':'host','ADMIN_ID':'6'})[:2],('host',{6}))
            self.assertRaises(SystemExit,config,root,{'ADMIN_ID':'bad'})
            self.assertRaises(SystemExit,config,root,{'BOT_TOKEN':''})

    def test_maintenance(self):
        self.act('home',2)
        self.setting('signup',0)
        self.assertIn('приостановлена',self.act('home',3)[0])
        self.assertIn('Pluma',self.act('home',2)[0])
        self.setting('open',0)
        self.assertIn('перерыв',self.act('home',2)[0])
        self.setting('open',1)
        self.assertIn('Pluma',self.act('home',2)[0])

    def test_saved_limit(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            self.db.close()
            self.db=bot.database(d+'/test.db')
            button=key(self.act('pick:0:1:0',2),'Сыграть')
            self.setting('limit',5)
            self.db.close()
            self.db=bot.database(d+'/test.db')
            self.assertIn('Лимит ставки',self.act(button,2)[0])
            self.assertIn('Проверь',self.act('stake:6',2)[0])
            self.act('stake:5',2)
            self.setting('0',0)
            self.assertIn('недоступна',self.act('game:0:1',2)[0])
            self.db.close()

    def test_promo(self):
        k=key(self.act('admin:make:125:2'),'Выпустить')
        self.act(k)
        self.act(k)
        codes=self.db.execute('SELECT code FROM promos').fetchall()
        self.assertEqual(len(codes),1)
        for uid in [2,2,3,4]:
            self.act('/start p'+codes[0][0],uid)
        self.assertEqual([r[0] for r in self.db.execute('SELECT balance FROM players WHERE id>1 ORDER BY id')],[1125,1125,1000])

    def test_report(self):
        self.act(key(self.act('pick:0:1:0'),'Сыграть'))
        self.assertIn('Поставлено  10',self.act('admin:report:7')[0])
        self.assertIn('Доступ закрыт',self.act('admin:report:1',2)[0])

    def test_spins(self):
        self.act('claim',2)
        for op in ['spins:2:50','timer:2']:
            self.act(key(self.act('admin:'+op),'Подтвердить'))
        self.assertEqual(tuple(self.db.execute('SELECT spins,bonus FROM players WHERE id=2').fetchone()),(52,0))

    def test_feature_flags(self):
        for name,action in [('bonus','claim'),('refs','invite'),('gifts','amount:check:0')]:
            self.setting(name,0)
            self.assertIn('временно отключены',self.act(action,2)[0])
            self.setting(name,1)
