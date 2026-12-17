const desk = document.querySelector('#reading-desk');
if (desk) {
  const source = document.querySelector('#source-text');
  const output = document.querySelector('#ai-output');
  const status = document.querySelector('#ai-status');
  const keep = document.querySelector('#keep-draft');
  let selection = '', lastText = '', lastOutput = '';
  document.addEventListener('selectionchange', () => {
    const s = window.getSelection();
    if (s && source.contains(s.anchorNode) && source.contains(s.focusNode)) selection = s.toString().trim();
  });
  const fillNote = (text, quote) => {
    document.querySelector('#note-ai').value = text;
    document.querySelector('#note-quote').value = quote;
    document.querySelector('#notes').scrollIntoView({behavior:'smooth'});
  };
  keep.addEventListener('click', () => fillNote(lastOutput,lastText));
  document.querySelectorAll('.history-copy').forEach(button => button.addEventListener('click', () => {
    const history = button.closest('.history');
    let quote = source.textContent;
    try { quote = JSON.parse(history.querySelector('pre').textContent).current.text; } catch (_) {}
    fillNote(button.dataset.output, quote);
  }));
  document.querySelectorAll('[data-task]').forEach(button => button.addEventListener('click', async () => {
    if (!document.querySelector('#consent').checked) { status.textContent='请先勾选发送范围确认。'; return; }
    const text = document.querySelector('#manual-text').value.trim() || selection || source.textContent.trim();
    const task = button.dataset.task;
    document.querySelectorAll('[data-task]').forEach(b => { b.disabled=true; b.classList.toggle('selected',b===button); });
    keep.disabled=true;
    status.textContent='正在请求模型，请稍候…';
    output.textContent=''; document.querySelector('#ai-sources').replaceChildren();
    try {
      const response = await fetch(`/papers/${desk.dataset.paper}/ai`, {
        method:'POST',headers:{'Content-Type':'application/json','X-CSRF-Token':document.querySelector('meta[name=csrf]').content},
        body:JSON.stringify({task,segment_id:Number(desk.dataset.segment),text,question:document.querySelector('#question').value,consent:true})
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || '请求失败，请刷新页面重试。');
      lastOutput=data.output; lastText=text; output.textContent=data.output;
      status.textContent='生成完成 · AI 辅助内容，待核对 · 已保存生成历史'; keep.disabled=false;
      for (const ref of data.sources) {
        const link=document.createElement('a'); link.href=`?segment=${ref.id}`;
        link.textContent=`来源：第 ${ref.page} 页 · #${ref.id}`; document.querySelector('#ai-sources').append(link);
      }
    } catch(error) { status.textContent=error.message; output.textContent='本次未生成有效结果。你可以继续阅读和手动记录笔记。'; }
    finally { document.querySelectorAll('[data-task]').forEach(b => b.disabled=false); }
  }));
}
