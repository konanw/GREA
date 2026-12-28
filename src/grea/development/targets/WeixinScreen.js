// The picture follows the window: WeChat on a computer, folding phones and split screens change its size while the game runs. The converter
// reads the size once at the start, and on a computer it reads the screen instead of the window, so the picture is stretched.
const { canvas, WXGameKit } = GameGlobal;

function follow(width, height) {
  if (!width || !height) return;
  canvas.getBoundingClientRect = () => ({ top: 0, left: 0, width, height });
  [canvas, document.body].forEach((node) => {
    Object.defineProperty(node, 'clientWidth', { get: () => width * window._ScaleRate, configurable: true });
    Object.defineProperty(node, 'clientHeight', { get: () => height * window._ScaleRate, configurable: true });
  });
  const known = WXGameKit.loader && WXGameKit.loader.systemInfo;
  if (known) Object.assign(known, { width, height });
}

const { windowWidth, windowHeight, screenWidth, screenHeight } = wx.getWindowInfo ? wx.getWindowInfo() : wx.getSystemInfoSync();
if (windowWidth !== screenWidth || windowHeight !== screenHeight) follow(windowWidth, windowHeight);
if (wx.onWindowResize) wx.onWindowResize(size => follow(size.windowWidth, size.windowHeight));
