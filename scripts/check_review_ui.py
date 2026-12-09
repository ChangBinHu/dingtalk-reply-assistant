"""Optional browser acceptance check. Requires playwright; all sends are fake."""
import sys
import tempfile
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from assistant_app.service import Service
from assistant_app.server import make_server
from playwright.sync_api import sync_playwright, expect


def main():
    with tempfile.TemporaryDirectory() as temp:
        sent=[]
        service=Service(Path(temp), sender=lambda task: sent.append(task) or 'fake receipt')
        task=service.store.ingest(dict(key='fake',kind='group',target='fake-group',sender='测试联系人',
                                       text='<script>alert(1)</script> Crushie 故事列表问题',source='live'))
        service.store.start_analysis(task['id'],'crushie')
        service.store.finish_analysis(task['id'],dict(reply='旧草稿',summary='测试结论',analysis='模拟分析',evidence=[],uncertainties=[]),{})
        server=make_server(service,0)
        thread=threading.Thread(target=server.serve_forever,daemon=True)
        thread.start()
        try:
            with sync_playwright() as p:
                browser=p.chromium.launch(headless=True,executable_path='/Applications/Google Chrome.app/Contents/MacOS/Google Chrome')
                page=browser.new_page(viewport={'width':1440,'height':1000})
                errors=[]
                page.on('pageerror',lambda e: errors.append(str(e)))
                page.goto(f'http://127.0.0.1:{server.server_port}',wait_until='networkidle')
                page.locator('#task-list button').click()
                page.locator('#draft-input').fill('这是一条由用户修改并审核的回复。')
                page.get_by_role('button',name='保存草稿',exact=True).click()
                expect(page.get_by_role('button',name='保存草稿',exact=True)).to_be_enabled()
                page.get_by_role('button',name='重新分析',exact=True).click()
                expect(page.locator('#detail .badge')).to_have_text('排队中',timeout=7000)
                service.store.start_analysis(task['id'],'crushie')
                service.store.finish_analysis(task['id'],dict(reply='重新分析的草稿',summary='测试结论',analysis='模拟分析',evidence=[],uncertainties=[]),{})
                expect(page.locator('#detail .badge')).to_have_text('待审核',timeout=7000)
                page.locator('#draft-input').fill('这是一条由用户修改并审核的回复。')
                page.get_by_role('button',name='审核并发送',exact=True).click()
                page.locator('#send-dialog[open]').wait_for()
                assert page.locator('#send-preview').inner_text()=='这是一条由用户修改并审核的回复。'
                assert len(sent)==0, 'preview must not send'
                page.locator('#send-cancel').click()
                assert len(sent)==0, 'cancel must not send'
                page.get_by_role('button',name='审核并发送',exact=True).click()
                page.locator('#send-confirm').click()
                expect(page.locator('#detail .badge')).to_have_text('已发送')
                assert len(sent)==1
                assert sent[0]['target']=='fake-group'
                assert sent[0]['draft']=='这是一条由用户修改并审核的回复。'
                assert page.locator('#detail script').count()==0
                page.locator('#nav-settings').click()
                page.locator('#private-mode').select_option('all')
                expect(page.locator('#contacts-card')).to_be_hidden()
                page.locator('#save-settings').click()
                expect(page.locator('#save-settings')).to_be_enabled()
                assert service.config.get()['private_mode']=='all'
                page.locator('#private-mode').select_option('contacts')
                expect(page.locator('#contacts-card')).to_be_visible()
                page.locator('#private-mode').select_option('off')
                expect(page.locator('#contacts-card')).to_be_hidden()
                assert not errors, errors
                print('PASS: edit, save, exact preview, cancel without send, explicit confirm, exact target, XSS text, no JS errors')
                browser.close()
        finally:
            server.shutdown()
            server.server_close()
            thread.join()


if __name__=='__main__':
    main()
