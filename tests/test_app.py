import io
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch, Mock

import requests
from pypdf import PdfWriter
from pypdf.generic import DictionaryObject, NameObject, DecodedStreamObject

from app import create_app


def pdf_bytes():
    writer = PdfWriter()
    for words in ('Semantic communication uses context.', 'This is the second page.'):
        page = writer.add_blank_page(width=612,height=792)
        font = DictionaryObject({NameObject('/Type'):NameObject('/Font'),NameObject('/Subtype'):NameObject('/Type1'),NameObject('/BaseFont'):NameObject('/Helvetica')})
        page[NameObject('/Resources')] = DictionaryObject({NameObject('/Font'):DictionaryObject({NameObject('/F1'):writer._add_object(font)})})
        content = DecodedStreamObject()
        content.set_data(f'BT /F1 12 Tf 50 700 Td ({words}) Tj ET'.encode())
        page[NameObject('/Contents')] = writer._add_object(content)
    out=io.BytesIO(); writer.write(out); return out.getvalue()


class ReadingTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.app=create_app(self.temp.name,testing=True)
        self.client=self.app.test_client()
        self.client.get('/')
        with self.client.session_transaction() as session: self.token=session['csrf']

    def tearDown(self): self.temp.cleanup()

    def post(self,path,**fields):
        return self.client.post(path,data={'csrf':self.token,**fields},follow_redirects=True)

    def rows(self,sql):
        with closing(sqlite3.connect(Path(self.temp.name)/'library.sqlite3')) as con:
            con.row_factory=sqlite3.Row
            return con.execute(sql).fetchall()

    def seed(self):
        result=self.post('/import',title='Token paper',text='First known paragraph.\n\nSecond unread paragraph.\n\nThird current paragraph.\n\nFourth future paragraph.')
        self.assertEqual(result.status_code,200)
        return self.rows('SELECT * FROM segments ORDER BY ordinal')

    def config(self):
        self.post('/settings',base='https://example.com/v1',model='test-model',key='test-secret',background='通信原理基础')

    def ai(self,task,sid):
        return self.client.post('/papers/1/ai',headers={'X-CSRF-Token':self.token},json={'task':task,'segment_id':sid,'consent':True})

    def test_pdf_pages_duplicate_original(self):
        raw=pdf_bytes()
        res=self.post('/import',pdf=(io.BytesIO(raw),'paper.pdf'))
        self.assertEqual(res.status_code,200)
        self.assertEqual([r['page'] for r in self.rows('SELECT * FROM segments')],[1,2])
        original=self.client.get('/papers/1/pdf')
        self.assertEqual(original.data,raw); original.close()
        self.post('/import',pdf=(io.BytesIO(raw),'renamed.pdf'))
        self.assertEqual(len(self.rows('SELECT * FROM papers')),1)

    def test_delete_pdf_and_history_only_for_selected_paper(self):
        raw = pdf_bytes()
        self.post('/import', title='A <B>', pdf=(io.BytesIO(raw), 'paper.pdf'))
        paper = self.rows('SELECT * FROM papers')[0]
        self.post('/papers/1/read', segment_id=1, read='1')
        self.post('/papers/1/notes', segment_id=1, title='Remove me')
        self.config()
        with patch('app.requests.post', return_value=Mock(status_code=200,
                   json=lambda: {'choices':[{'message':{'content':'translation'}}]})):
            self.assertEqual(self.ai('translate', 1).status_code, 200)
        self.post('/import', title='Keep', text='Other text')
        self.post('/papers/2/notes', segment_id=3, title='Keep me')
        html = self.client.get('/').get_data(as_text=True)
        self.assertIn('确定删除《A &lt;B&gt;》吗？', html)
        self.assertIn('action="/papers/1/delete"', html)
        self.assertIn('href="/export?paper=1"', html)
        self.assertIn('name="digest" value="' + paper['digest'] + '"', html)
        result = self.post('/papers/1/delete', digest=paper['digest'], q='Keep')
        self.assertIn('文献及相关记录已删除', result.get_data(as_text=True))
        self.assertEqual(result.request.args['q'], 'Keep')
        self.assertEqual(self.client.get('/papers/1').status_code, 404)
        self.assertEqual(self.client.get('/papers/2').status_code, 200)
        self.assertEqual([r['title'] for r in self.rows('SELECT * FROM notes')], ['Keep me'])
        self.assertEqual([r['paper_id'] for r in self.rows('SELECT * FROM segments')], [2])
        self.assertFalse(self.rows('SELECT * FROM runs'))
        self.assertFalse(self.rows('PRAGMA foreign_key_check'))
        self.assertEqual(list((Path(self.temp.name)/'papers').iterdir()), [])
        self.post('/import', pdf=(io.BytesIO(raw), 'again.pdf'))
        self.assertEqual(len(self.rows('SELECT * FROM papers')), 2)

    def test_delete_text_csrf_and_stale_tab(self):
        self.seed()
        digest = self.rows('SELECT digest FROM papers')[0][0]
        route = '/papers/1/delete'
        self.assertEqual(self.client.get(route).status_code, 405)
        self.assertEqual(self.client.post(route, data={'digest':digest}).status_code, 403)
        self.assertEqual(self.post(route, digest=digest).status_code, 200)
        self.assertFalse(self.rows('SELECT * FROM papers'))
        self.assertEqual(self.post(route, digest=digest).status_code, 404)
        self.post('/import', title='New', text='New paper')
        self.post(route, digest=digest)
        self.assertEqual(self.rows('SELECT title FROM papers')[0][0], 'New')

    def test_delete_locked_or_missing_pdf(self):
        self.post('/import', pdf=(io.BytesIO(pdf_bytes()), 'paper.pdf'))
        self.post('/papers/1/notes', segment_id=1, title='Still here')
        paper = self.rows('SELECT * FROM papers')[0]
        pdf = Path(self.temp.name)/'papers'/paper['filename']
        with patch.object(Path, 'rename', side_effect=PermissionError):
            result = self.post('/papers/1/delete', digest=paper['digest'])
        self.assertIn('删除失败', result.get_data(as_text=True))
        self.assertTrue(pdf.is_file())
        self.assertTrue(self.rows('SELECT * FROM notes'))
        pdf.unlink()
        self.post('/papers/1/delete', digest=paper['digest'])
        self.assertFalse(self.rows('SELECT * FROM papers'))

    def test_bad_pdf_and_scan_rejected(self):
        self.post('/import',pdf=(io.BytesIO(b'bad'),'broken.pdf'))
        self.post('/import',pdf=(io.BytesIO(b'%PDF-broken'),'broken.pdf'))
        writer=PdfWriter(); writer.add_blank_page(100,100); out=io.BytesIO(); writer.write(out)
        result=self.post('/import',pdf=(io.BytesIO(out.getvalue()),'scan.pdf'))
        self.assertIn('没有提取到文字',result.get_data(as_text=True))
        self.assertEqual(len(self.rows('SELECT * FROM papers')),0)

    def test_progress_and_reopen(self):
        seg=self.seed()
        for s in seg: self.post('/papers/1/read',segment_id=s['id'],read='1')
        self.assertEqual(self.rows('SELECT status FROM papers')[0][0],'已读完')
        self.post('/papers/1/read',segment_id=seg[0]['id'],read='0')
        self.assertEqual(self.rows('SELECT status FROM papers')[0][0],'阅读中')
        self.client.get('/papers/1?segment='+str(seg[2]['id']))
        new=create_app(self.temp.name,testing=True).test_client()
        result=new.get('/papers/1')
        self.assertIn('data-segment="'+str(seg[2]['id'])+'"',result.get_data(as_text=True))

    def test_note_edit_search_export_and_source(self):
        seg=self.seed()
        self.post('/papers/1/notes',segment_id=seg[0]['id'],kind='疑问',title='Token 含义',quote='First known paragraph.',ai='AI draft',personal='我的理解')
        self.assertIn('Token 含义',self.client.get('/knowledge?q=Token&state=unresolved').get_data(as_text=True))
        self.post('/notes/1/edit',kind='疑问',title='Token 已理解',quote='First known paragraph.',personal='上下文',verified='on',resolved='on')
        self.assertNotIn('Token 已理解',self.client.get('/knowledge?state=unresolved').get_data(as_text=True))
        res=self.client.get('/export'); text=res.data.decode('utf-8-sig'); res.close()
        self.assertIn('Token 已理解',text); self.assertIn('已核对',text); self.assertIn('PDF 页序：1',text)
        self.assertIn('上下文',self.client.get('/knowledge?q=上下文').get_data(as_text=True))
        self.post('/notes/1/delete'); self.assertEqual(len(self.rows('SELECT * FROM notes')),0)

    def test_csrf_cross_paper_and_html_escape(self):
        seg=self.seed()
        self.assertEqual(self.client.post('/papers/1/read',data={'segment_id':seg[0]['id'],'read':'1'}).status_code,403)
        self.post('/import',title='Other',text='Another paper.')
        self.assertEqual(self.post('/papers/2/notes',segment_id=seg[0]['id'],kind='笔记',title='wrong').status_code,404)
        self.post('/papers/1/notes',segment_id=seg[0]['id'],kind='笔记',title='<script>alert(1)</script>')
        html=self.client.get('/knowledge').get_data(as_text=True)
        self.assertNotIn('<script>alert(1)</script>',html); self.assertIn('&lt;script&gt;',html)

    def test_context_only_marked_previous_and_history(self):
        seg=self.seed(); self.config()
        for s in (seg[0],seg[3]): self.post('/papers/1/read',segment_id=s['id'],read='1')
        response=Mock(status_code=200)
        response.json.return_value={'choices':[{'message':{'content':'前文回顾：测试回复'}}]}
        with patch('app.requests.post',return_value=response) as api:
            result=self.ai('context',seg[2]['id'])
            self.assertEqual(result.status_code,200)
            sent=json.loads(api.call_args.kwargs['json']['messages'][1]['content'])
            self.assertEqual([s['id'] for s in sent['read_context']],[seg[0]['id']])
            self.assertNotIn('test-secret',json.dumps(sent))
            self.assertFalse(api.call_args.kwargs['allow_redirects'])
            self.ai('translate',seg[2]['id'])
            sent=json.loads(api.call_args.kwargs['json']['messages'][1]['content'])
            self.assertEqual(sent['read_context'],[])
        self.assertEqual(len(self.rows('SELECT * FROM runs')),2)
        html=self.client.get('/papers/1?segment='+str(seg[2]['id'])).get_data(as_text=True)
        self.assertIn('前文回顾：测试回复',html)

    def test_configuration_and_model_errors(self):
        seg=self.seed()
        self.assertEqual(self.ai('translate',seg[0]['id']).status_code,400)
        self.config()
        self.assertNotIn('test-secret',self.client.get('/settings').get_data(as_text=True))
        self.assertNotIn('test-secret',str(self.rows('SELECT * FROM settings')))
        with patch('app.requests.post',side_effect=requests.Timeout):
            self.assertEqual(self.ai('translate',seg[0]['id']).status_code,504)
        with patch('app.requests.post',return_value=Mock(status_code=401)):
            self.assertEqual(self.ai('translate',seg[0]['id']).status_code,502)
        with patch('app.requests.post',return_value=Mock(status_code=200,json=lambda:{})):
            self.assertEqual(self.ai('translate',seg[0]['id']).status_code,502)
        self.assertEqual(len(self.rows('SELECT * FROM runs')),0)

    def test_metadata_filters_all_pages_render(self):
        self.seed()
        self.post('/papers/1/edit',title='New title',authors='Author',year='2025',source='https://example.com/paper',tags='token,通信')
        self.assertIn('New title',self.client.get('/?q=通信').get_data(as_text=True))
        for route in ('/','/papers/1','/papers/1/edit','/knowledge','/settings'):
            self.assertEqual(self.client.get(route).status_code,200,route)
        self.assertEqual(self.post('/papers/1/edit',title='Title',source='javascript:alert(1)').status_code,400)


if __name__=='__main__': unittest.main()
