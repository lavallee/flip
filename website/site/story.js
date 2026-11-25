/* Play the command receipts captured by the site build. */
(() => {
  const oldSections = ['proof-ask', 'proof-refusal', 'proof-result', 'rules', 'facts'];
  if (oldSections.includes(location.hash.slice(1))) {
    location.replace('research.html' + location.hash);
    return;
  }
  const steps = window.__FLIP_BOOK__.steps;
  const refused = steps.find(step => step.id === 'refused').command_outputs[0];
  const corroborated = steps.find(step => step.id === 'gaps').command_outputs;
  const frames = [refused, ...['flip claim source add C6', 'flip claim status C6 verified'].map(prefix => corroborated.find(row => row.command.startsWith(prefix)))];
  const states = ['Verification refused', 'Sources linked', 'Claim verified'];
  const get = id => document.getElementById(id);
  const diagram = get('witnesses');
  const svg = (tag, attributes, value) => {
    const node = document.createElementNS('http://www.w3.org/2000/svg', tag);
    Object.entries(attributes).forEach(([key,val]) => node.setAttribute(key,val));
    if (value) node.textContent = value;
    diagram.appendChild(node);
    return node;
  };
  let frame = 0, timer, visible = false;
  const motion = matchMedia('(prefers-reduced-motion: reduce)');
  let playing = !motion.matches;
  function render() {
    diagram.replaceChildren();
    const count = frame === 0 ? 1 : 6;
    for(let i=0;i<6;i++){
      const x=55+106*i, active=i<count;
      svg('path',{d:`M ${x} 108 C ${x} 65, 320 95, 320 44`,fill:'none',stroke:active?'#aa316e':'#b9c9cd','stroke-width':active?3:1,'stroke-dasharray':active?'none':'3 6'});
      svg('path',{d:`M ${x-28} 110 h 42 l 14 14 v 39 h -56 z`,fill:active?'#f3dfeb':'#f2f4f1',stroke:active?'#a32a67':'#a7b8c1','stroke-width':1.6});
      svg('path',{d:`M ${x+14} 111 v 13 h 13`,fill:'none',stroke:active?'#a32a67':'#a7b8c1'});
      svg('text',{x,y:146,'text-anchor':'middle','font-size':19,'font-family':'Fragment Mono,monospace',fill:active?'#80254f':'#556878'},'F'+(6+i));
    }
    svg('rect',{x:247,y:8,width:146,height:42,rx:3,fill:'#123452'});
    svg('text',{x:320,y:36,'text-anchor':'middle','font-size':19,'font-family':'Fragment Mono,monospace',fill:'#fff'},'CLAIM C6');
    diagram.setAttribute('aria-label',count+' linked sources. '+states[frame]);
    get('stamp').textContent=states[frame];
    get('invocation').textContent='$ '+frames[frame].command;
    get('response').textContent=frames[frame].stdout.split(';')[0].replace(/ and no grade-A source.*/, '…');
    get('position').textContent=(frame+1)+' / 3';
    get('play').textContent=playing?'Pause replay':'Play replay';
  }
  function schedule(){clearTimeout(timer);if(playing && visible && !document.hidden)timer=setTimeout(()=>{frame=(frame+1)%3;render();schedule()},5200)}
  get('play').onclick=()=>{playing=!playing;render();schedule()};
  get('advance').onclick=()=>{playing=false;frame=(frame+1)%3;render();schedule()};
  motion.addEventListener('change',()=>{if(motion.matches){playing=false;render();schedule()}});
  new IntersectionObserver(([entry])=>{visible=entry.isIntersecting;schedule()}).observe(diagram);
  document.addEventListener('visibilitychange',schedule);
  document.querySelectorAll('[data-source-id]').forEach(a=>{a.hash=a.dataset.sourceId});
  document.querySelectorAll('[data-record-id]').forEach(a=>{a.hash=a.dataset.recordId});
  get('play').parentElement.hidden=false;
  render();
})();
