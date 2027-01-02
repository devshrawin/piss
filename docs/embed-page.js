// The /embed/ page: the options change both the previews and the code to copy.
const SIZES = { counter: { small: [300, 160], medium: [360, 200], large: [480, 260] }, chart: { small: [360, 240], medium: [600, 320], large: [800, 420] } };
const options = document.getElementById('options');

function update() {
  const value = (id) => document.getElementById(id).value;
  for (const item of document.querySelectorAll('.embed-item')) {
    const widget = item.dataset.widget;
    const query = new URLSearchParams();
    if (value('theme') !== 'auto') query.set('theme', value('theme'));
    if (value('size') !== 'medium') query.set('size', value('size'));
    if (widget === 'chart' && value('days') !== '90') query.set('days', value('days'));
    const [width, height] = SIZES[widget][value('size')];
    const search = query.size ? `?${query}` : '';
    const frame = item.querySelector('iframe');
    frame.width = width;
    frame.height = height;
    frame.src = `${widget}/${search}`;
    const code = item.querySelector('code');
    code.textContent = code.textContent.replace(/src="([^"?]*)[^"]*"/, `src="$1${search}"`)
      .replace(/width="\d+"/, `width="${width}"`).replace(/height="\d+"/, `height="${height}"`);
  }
}

options.hidden = false;
options.addEventListener('change', update);
for (const item of document.querySelectorAll('.embed-item')) {
  const button = item.querySelector('button');
  button.hidden = false;
  button.addEventListener('click', async () => {
    const code = item.querySelector('code');
    try {
      await navigator.clipboard.writeText(code.textContent);
      button.textContent = 'Copied';
    } catch {
      getSelection().selectAllChildren(code);
      button.textContent = 'Press Ctrl or Cmd + C';
    }
    setTimeout(() => { button.textContent = 'Copy code'; }, 2500);
  });
}
update();
