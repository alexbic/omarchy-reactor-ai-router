import json
from pathlib import Path
from unittest import TestCase
from reactor import app, preferences, routing
from test_reactor import message


class AutoRoles(TestCase):
    def setUp(self):
        preset=Path(__file__).resolve().parents[1]/'examples/auto-roles.json'
        rules=preferences.Preferences(preset)
        rules.load()
        base={}
        for name,p in rules.saved.items():
            provider=name.split('-')[0] if name.startswith(('codex-','claude-')) else 'local'
            base[name]=dict(id=name,role='cloud' if provider!='local' else 'gpu',provider=provider,
                            ctx=65536 if name=='qwen3.8-27b' else 8192,tools='tools' in p['tasks'])
        base['inkling-2-mini-llamacpp'].update(role='omarchy',ctx=262144)
        self.rows=rules.apply(base)

    def test_profiles_without_jev(self):
        cases={
            'llama-3.2-3b-igpu':['Привет!', 'Сколько дней в неделе?', 'Что такое радуга?'],
            'blackfrost-qwen3.8-27b':['Сгенерируй видео о маяке','Нарисуй кота','Создай фотографию леса',
                                     'Напиши промпт для картинки','Составь раскадровку ролика'],
            'gemma-4-31b':['Подготовь текст для сайта', 'Переведи письмо на испанский',
                           'Напиши статью о программировании','Сократи отчёт','Перепиши письмо'],
            'deepseek-r1-32b':['Реши уравнение x + 3 = 9','Докажи теорему','Рассчитай вероятность'],
            'inkling-2-mini-llamacpp':['Найди регрессию в коде, исправь её и запусти тесты',
                                       'Почему падают тесты?', 'Разбери diff из трёх модулей',
                                       'Проверь pull request', 'Explain the traceback'],
            'gpt-oss-20b':['Перезапусти службу nginx', 'Обнови пакеты в Omarchy',
                           'Проверь диски на сервере через SSH','Посмотри журнал systemd'],
            'qwen3.8-27b':['Напиши функцию на Python', 'Создай логотип','Сохрани логотип в файл logo.svg',
                           'Исправь код в проекте','Проведи ревью кода','Запусти тесты', 'Разработай REST API'],
            'mistral-small-3.2-24b':['Создай каталог demo','Открой браузер','Переименуй файл',
                                    'Извлеки поля из текста в CSV'],
            'codex-gpt-6.2-sol':['Используй облако: ревью кода на Rust','Codex: переведи текст'],
            'claude-haiku-5-5':['Облако: подготовь деловое письмо','Claude: предложи код теста'],
        }
        for expected,examples in cases.items():
            for text in examples:
                with self.subTest(text=text):
                    self.assertEqual(routing.route_auto(message(text=text),self.rows,{})[0],expected)

    def test_inkling_selection_and_unavailable_fallback(self):
        name='inkling-2-mini-llamacpp'
        tool=dict(type='function',function=dict(name='read_test_result'))
        for decision in (None,('tools',name)):
            b=message(text='Найди регрессию в коде и исправь её',tools=[tool])
            self.assertEqual(routing.route_auto(b,self.rows,{},decision),
                             (name,'jev' if decision else 'keyword','tools','tools'))
            self.assertEqual(b['tools'],[tool])
            self.assertEqual(routing.route_auto(b,self.rows,{},decision,
                                               lambda k,r:k!=name)[0],'qwen3.8-27b')
        b=message(text='Объясни код '+'a'*210000)
        self.assertEqual(routing.route_auto(b,self.rows,{},('code','qwen3.8-27b'))[0],name)
        self.assertNotIn(name,routing.cards_for(routing.auto_rows(message(text='Облако: проверь diff'),self.rows)))

    def test_cloud_requires_current_directive(self):
        for text in ['Не используй облако: напиши код','Расскажи о Claude','Облако:','через облако можно?',
                     'Фраза «Codex: напиши код»','Как включить Codex?', 'cloud storage','Привет']:
            b=message(text=text)
            b['messages'].insert(0,dict(role='user',content='Claude: переведи письмо'))
            self.assertFalse(any(r['role']=='cloud' for r in routing.auto_rows(b,self.rows).values()))
            self.assertNotEqual(routing.route_auto(b,self.rows,{},('short','codex-gpt-6.2-sol'))[0],'codex-gpt-6.2-sol')
        b=message(text='Claude: переведи письмо')
        with self.assertRaisesRegex(routing.Rejected,'cloud_auto_unavailable'):
            routing.route_auto(b,{k:r for k,r in self.rows.items() if r['provider']!='claude'},{})
        b['messages'].insert(0,dict(role='tool',content='private',tool_call_id='1'))
        with self.assertRaisesRegex(routing.Rejected,'cloud_tool_history'):
            routing.route_auto(b,self.rows,{})

    def test_media_tools_and_text_only(self):
        for intent,text in [('image','Создай изображение леса'),('video','Сделай видео про лес')]:
            tool=dict(type='function',function=dict(name='generate_'+intent))
            b=message(text=text,tools=[tool])
            picked=routing.route_auto(b,self.rows,{},(intent,'blackfrost-qwen3.8-27b'))
            self.assertEqual(picked[2:],(intent,'tools'))
            self.assertTrue(self.rows[picked[0]]['tools'])
            self.assertEqual(b['tools'],[tool])
            for opts in [{},dict(tools=[tool],tool_choice='none'),dict(tools=[dict(function=dict(name='write'))])]:
                b=message(text=text,**opts)
                self.assertEqual(routing.route_auto(b,self.rows,{})[2:],(intent,'chat'))
                self.assertNotIn('tools',b)
                self.assertIn('No generator',b['messages'][0]['content'])
            forced=dict(type='function',function=dict(name='write'))
            with self.assertRaisesRegex(routing.Rejected,'generation_unavailable'):
                routing.route_auto(message(text=text,tools=[tool,forced],tool_choice=forced),self.rows,{})

    def test_media_banner_in_json_and_stream(self):
        for intent in ('image','video'):
            headers={'X-Reactor-Intent':intent,'X-Reactor-Task':'chat'}
            notice=app.media_notice(headers)
            self.assertIn('не создан',notice)
            for kind,parts in [('message',['brief']),('delta',[None,'','b','rief'])]:
                seen=set()
                output=''
                for content in parts:
                    item={'choices':[{'index':0,kind:{'content':content}}]}
                    app.mark_brief(item,notice,seen)
                    output+=item['choices'][0][kind]['content'] or ''
                self.assertEqual(output,notice+'brief')
            headers['X-Reactor-Task']='tools'
            self.assertFalse(app.media_notice(headers))

    def test_unavailable_and_context(self):
        b=message(text='Привет!')
        self.assertEqual(routing.route_auto(b,self.rows,{},available=lambda k,r:k.endswith('-cpu'))[0],'llama-3.2-3b-cpu')
        b=message(text='Сократи отчёт '+'a'*28000)
        self.assertEqual(routing.route_auto(b,self.rows,{})[0],'inkling-2-mini-llamacpp')
        without_inkling={k:r for k,r in self.rows.items() if r['role']!='omarchy'}
        self.assertEqual(routing.route_auto(b,without_inkling,{})[0],'qwen3.8-27b')
