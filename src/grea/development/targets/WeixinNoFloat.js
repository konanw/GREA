// Only for weixin-run --like-iphone: 32-bit float textures cannot be drawn into, as in mini-games on iPhones. The DevTools allow it, so a
// render setting that leaves an iPhone black looks right there.
const { canvas } = GameGlobal;
const REFUSED = 'EXT_color_buffer_float';
const open = canvas.getContext;
canvas.getContext = function getContext(...words) {
  const graphics = open.apply(this, words);
  if (!graphics || graphics.greaRefuses) return graphics;
  graphics.greaRefuses = true;
  const list = graphics.getSupportedExtensions;
  const take = graphics.getExtension;
  graphics.getSupportedExtensions = () => (list.call(graphics) || []).filter(name => name !== REFUSED);
  graphics.getExtension = name => (name === REFUSED ? null : take.call(graphics, name));
  return graphics;
};
