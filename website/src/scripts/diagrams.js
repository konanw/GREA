// Draws ```mermaid blocks, as GitHub does. The library is part of this site and is loaded only by pages that have a diagram.
const blocks = [...document.querySelectorAll('pre[data-language="mermaid"]')].map((pre) => {
  const source = [...pre.querySelectorAll('.ec-line')].map((line) => line.textContent.replace(/\n$/, '')).join('\n');
  const figure = document.createElement('div');
  figure.className = 'diagram';
  figure.setAttribute('role', 'img');
  const block = pre.closest('.expressive-code') ?? pre;
  // The first block of a page carries the styles of all its code blocks.
  document.head.append(...block.querySelectorAll('link[rel="stylesheet"]'));
  block.replaceWith(figure);
  return { source, figure };
});

if (blocks.length) {
  const { default: mermaid } = await import('mermaid');
  const draw = async () => {
    const dark = document.documentElement.dataset.theme !== 'light';
    mermaid.initialize({ startOnLoad: false, securityLevel: 'strict', theme: dark ? 'dark' : 'neutral', fontFamily: getComputedStyle(document.body).fontFamily });
    for (const [index, { source, figure }] of blocks.entries()) figure.innerHTML = (await mermaid.render(`diagram-${index}`, source)).svg;
  };
  await draw();
  new MutationObserver(draw).observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] });
}
