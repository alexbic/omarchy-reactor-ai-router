"""Synthetic inputs only. No provider calls or installed profiles."""
from unittest import TestCase
from reactor import jev, privacy


class PrivacyTests(TestCase):
    def test_sensitive_values_and_operations(self):
        for text in (
            'Мой номер +1 (202) 555-0100', 'test@example.invalid', 'Проверь мой аккаунт',
            'Локально: скажи привет', 'облако: настрой VPN', 'Покажи настройки моей машины',
            'Проверь порт 192.0.2.12', 'host 2001:db8::1', 'domain /home/example/test',
            'Проверь .env', 'set up my wallet', 'seed phrase: dummy example',
            'Ключ API от сервиса', 'мой адрес 0x'+'a'*40, 'password="fake value"',
            '{"api_key":"example"}', 'token%3Dfiction', 'pa\u200bssword: demo',
            '-----BEGIN TEST PRIVATE KEY-----', 'my secret', 'открой настройки моего криптокошелька',
            'настрой соединение', 'local only: hello', 'Как работает мой кошелёк?',
            'Что такое токен? Мой пароль abc', 'что такое ключ?\npasswd: dummy',
            'текст '*400+' password=demo', 'q '*34000,
            'Покажи мои транзакции ETH', 'Сравни остатки на моих счетах',
            'Моя дата рождения 01.01.2000', 'поменяй DNS на этом ПК',
            'Проверь параметры этой машины', 'seed-фраза для восстановления',
            'облако: локально: ответь кратко', 'https://example.invalid/?sig=example',
            'my phone +1 202 555 0111', 'ключ доступа\nтест', 'read my SSH config',
        ):
            with self.subTest(text=text[:30]):
                self.assertTrue(privacy.local_only(dict(messages=[dict(role='user',content=text)])))
                with self.assertRaises(ValueError):
                    jev.payload(text,{'candidate':'writer'})

    def test_public_topics(self):
        for text in ('Что такое криптокошелёк?', 'Как работает аппаратный кошелёк?',
                     'Что такое токен?', 'Что такое пароль?', 'What is an API key?',
                     'Что такое VPN?', 'Сравни биткоин и эфир', 'Создай логотип в SVG',
                     'Codex: Напиши функцию на Python', 'Перезапусти службу nginx',
                     'Проверь скрипт на Python', 'Как устроен Bitcoin?', 'Объясни, как работает VPN'):
            with self.subTest(text=text):
                self.assertFalse(privacy.local_only(dict(messages=[dict(role='user',content=text)])))
                self.assertEqual(jev.payload(text,{'candidate':'writer'})['state']['task'],text)

    def test_public_cards_and_protected_card(self):
        roles={'a':'Системный администратор. Настройка пакетов, сети, SSH и прав доступа.',
               'b':'Разработчик. Написать функцию, скрипт или тесты.'}
        self.assertEqual(jev.payload('Составь план',roles)['questions']['fit']['criteria'],roles)
        for value in ['Описание token=fiction','мой пароль для теста','local only: demo']:
            with self.assertRaisesRegex(ValueError,'local_only'):
                jev.payload('Составь план',dict(roles,b=value))

    def test_overlap_consistency_and_scope(self):
        url='https://example.invalid/tmp/demo'
        text=f'Compare {url}\nwith {url} and /opt/demo'
        cards={'first':url,'second':'second'}
        result=jev.payload(text,cards)
        fake=result['questions']['fit']['criteria']['first']
        copy=result['state']['task']
        self.assertEqual(len(copy),len(text))
        self.assertEqual(len(fake),len(url))
        self.assertEqual(copy.count(fake),2)
        self.assertIn('\nwith ',copy)
        self.assertNotIn('example.invalid',copy)
        self.assertNotIn('/opt/',copy)
        self.assertTrue(all(a!=b for a,b in zip(url,fake)))
        self.assertEqual(cards['first'],url)
        self.assertNotEqual(jev.payload(text,cards)['state']['task'],copy)

    def test_preserve_sentence_and_repeat_same_alias(self):
        text='See https://example.invalid/path, then https://example.invalid/path.'
        copy,=privacy.masked_copy([text])
        self.assertEqual(copy.split(', then ')[0][4:],copy.split(', then ')[1][:-1])
        self.assertTrue(copy.endswith('.'))
        self.assertNotIn('example.invalid',copy)

    def test_mask_whole_input_before_shortening(self):
        head='x '*1021
        text=head+'https://example.invalid'
        sent=jev.payload(text,{'a':'writer'})['state']['task']
        self.assertEqual(len(sent),2048)
        self.assertTrue(sent.startswith(head))
        self.assertNotIn('https:',sent)
        with self.assertRaises(ValueError):
            jev.payload(head+' ok '*100+' token=synthetic',{'a':'writer'})

    def test_ambiguous_or_excessive_input(self):
        for text in ('/tmp/a '*4097,'abc\x00def'):
            with self.assertRaises(ValueError):
                jev.payload(text,{'a':'writer'})
        self.assertTrue(privacy.local_only({'messages':[{'role':'user','content':'Hello'}],
                                           'tools':[{'function':{'description':'token=demo'}}]}))
