"""Creator mini-game canvas identity and the desktop host's RGBA pixel operations."""

PATHS = ('HTMLCanvasElement', 'HTMLCanvasElement.prototype.width', 'HTMLCanvasElement.prototype.height',
         'HTMLCanvasElement.prototype.getContext', 'canvas', 'GameGlobal.screencanvas', 'document.createElement')

TEMPLATE = r'''
    private CLASSNAMEObject canvasPrototype;
    public CLASSNAMEObject ScreenCanvas { get; private set; }

    private sealed class Bitmap {
        internal int Width, Height;
        internal byte[] Pixels;
        internal CLASSNAMEObject Context;
        internal Bitmap(int width, int height) { Width = width; Height = height; }
        internal byte[] Storage() {
            if (Pixels == null) {
                long area = (long)Width * Height;
                if (area > (int.MaxValue / 4)) throw CLASSNAME.ThrowError("RangeError", "Canvas bitmap exceeds the managed buffer size");
                Pixels = new byte[(int)area * 4];
            }
            return Pixels;
        }
    }

    private static Bitmap BitmapOf(object value, string kind) {
        var record = value as CLASSNAMEObject;
        if (record != null && record.PrimitiveTag == kind && record.Slot is Bitmap) return (Bitmap)record.Slot;
        throw CLASSNAME.ThrowError("TypeError", "Incompatible " + kind + " receiver");
    }

    private static int PixelInt(object value) {
        double n = CLASSNAME.ToInteger(value);
        if (double.IsInfinity(n)) return 0;
        double mod = n % 4294967296d;
        if (mod < 0) mod += 4294967296d;
        return unchecked((int)(uint)mod);
    }

    private static void Dimension(CLASSNAMEObject proto, string key, bool width) {
        proto.DefineAccessor(key, Fn(0, (self, args) => {
            var b = BitmapOf(self, "HTMLCanvasElement");
            return width ? b.Width : b.Height;
        }));
        proto.Own(key).Setter = Fn(1, (self, args) => {
            var b = BitmapOf(self, "HTMLCanvasElement");
            int size = PixelInt(Arg(args, 0));
            if (size < 0) size = width ? 300 : 150;
            if (width) b.Width = size; else b.Height = size;
            b.Pixels = null;
            return CLASSNAME.Undefined;
        });
    }

    // The source adapter exports the screen canvas's constructor. A source object tagged with the
    // prototype passes instanceof but cannot borrow bitmap operations without a backing surface.
    public void OpenMiniGameCanvas(int screenWidth, int screenHeight) {
        if (screenWidth < 0 || screenHeight < 0) throw new System.ArgumentOutOfRangeException();
        if (ScreenCanvas != null) return;
        var constructor = new CLASSNAMEFunction(0, (r, a, fn) => { throw CLASSNAME.ThrowError("TypeError", "Illegal constructor"); });
        constructor.Properties.DefineData("name", "HTMLCanvasElement", false, false, true);
        canvasPrototype = (CLASSNAMEObject)constructor.ReadProperty("prototype");
        var contextPrototype = PixelContextPrototype();
        Dimension(canvasPrototype, "width", true);
        Dimension(canvasPrototype, "height", false);
        canvasPrototype.DefineHidden("getContext", Fn(1, (self, args) => {
            var bitmap = BitmapOf(self, "HTMLCanvasElement");
            if (CLASSNAME.ToStringValue(Arg(args, 0)) != "2d") return null;
            if (bitmap.Context == null) {
                bitmap.Context = new CLASSNAMEObject(contextPrototype) { Slot = bitmap, PrimitiveTag = "CanvasRenderingContext2D" };
                bitmap.Context.DefineData("canvas", self, false, true, false);
            }
            return bitmap.Context;
        }));
        CLASSNAME.DefineGlobal("HTMLCanvasElement", constructor);
        ScreenCanvas = NewCanvas(screenWidth, screenHeight);
        CLASSNAME.DefineGlobal("canvas", ScreenCanvas);
        var global = CLASSNAME.GlobalObject;
        if (global.Own("GameGlobal") == null) global.DefineHidden("GameGlobal", global);
        CLASSNAME.BindHostPath("GameGlobal.screencanvas", ScreenCanvas);
        var document = Namespace(global, "document");
        object previous = document.ReadKey("createElement");
        document.DefineHidden("createElement", Fn(1, (self, args) => {
            var tag = CLASSNAME.ToStringValue(Arg(args, 0));
            if (tag == "canvas") return NewCanvas(300, 150);
            if (CLASSNAME.IsCallable(previous)) return CLASSNAME.CallFunction(previous, self, args);
            throw CLASSNAME.HostNotBound("document.createElement(" + tag + ")");
        }));
    }

    private CLASSNAMEObject NewCanvas(int width, int height) {
        var canvas = new CLASSNAMEObject(canvasPrototype) { Slot = new Bitmap(width, height), PrimitiveTag = "HTMLCanvasElement" };
        canvas.DefineHidden("type", "canvas");
        return canvas;
    }

    private static CLASSNAMEObject ImageData(Bitmap b) {
        var result = new CLASSNAMEObject { Slot = b, PrimitiveTag = "ImageData" };
        var pixels = b.Storage();
        result.DefineData("data", CLASSNAME.NewTypedArray("Uint8Clamped", CLASSNAME.NewArrayBuffer(pixels), 0, pixels.Length), false, true, false);
        result.DefineData("width", b.Width, false, true, false); result.DefineData("height", b.Height, false, true, false);
        return result;
    }

    private static Bitmap ImageSize(int w, int h) {
        if (w == 0 || h == 0) throw CLASSNAME.ThrowError("IndexSizeError", "ImageData dimensions must be nonzero");
        if (w == int.MinValue || h == int.MinValue) throw CLASSNAME.ThrowError("RangeError", "ImageData size exceeds managed limits");
        return new Bitmap(System.Math.Abs(w), System.Math.Abs(h));
    }

    // Crop against source and destination in bitmap coordinates. A null source clears the destination.
    private static void CopyPixels(Bitmap source, Bitmap dest, long x, long y, long w, long h, long dx, long dy) {
        if (w < 0) { x += w; w = -w; }
        if (h < 0) { y += h; h = -h; }
        long left = System.Math.Max(x, -dx), top = System.Math.Max(y, -dy);
        long right = System.Math.Min(x + w, dest.Width - dx), bottom = System.Math.Min(y + h, dest.Height - dy);
        if (source != null) {
            left = System.Math.Max(left, 0); top = System.Math.Max(top, 0);
            right = System.Math.Min(right, source.Width); bottom = System.Math.Min(bottom, source.Height);
        }
        if (right <= left || bottom <= top || (source?.Pixels == null && dest.Pixels == null)) return;
        byte[] output = dest.Storage();
        int length = (int)(right - left) * 4;
        for (long row = top; row < bottom; row++) {
            int at = (int)(((row + dy) * dest.Width + left + dx) * 4);
            if (source?.Pixels == null) System.Array.Clear(output, at, length);
            else System.Buffer.BlockCopy(source.Pixels, (int)((row * source.Width + left) * 4), output, at, length);
        }
    }

    private static CLASSNAMEObject PixelContextPrototype() {
        var context = new CLASSNAMEObject();
        context.DefineHidden("createImageData", Fn(2, (r, a) => {
            BitmapOf(r, "CanvasRenderingContext2D");
            if (a.Length == 0) throw CLASSNAME.ThrowError("TypeError", "ImageData size required");
            if (a.Length == 1) {
                var b = BitmapOf(a[0], "ImageData");
                return ImageData(new Bitmap(b.Width, b.Height));
            }
            return ImageData(ImageSize(PixelInt(Arg(a, 0)), PixelInt(Arg(a, 1))));
        }));
        context.DefineHidden("getImageData", Fn(4, (r, a) => {
            var surface = BitmapOf(r, "CanvasRenderingContext2D");
            if (a.Length < 4) throw CLASSNAME.ThrowError("TypeError", "ImageData rectangle required");
            int w = PixelInt(Arg(a, 2)), h = PixelInt(Arg(a, 3));
            long x = PixelInt(Arg(a, 0)) + System.Math.Min(0L, w), y = PixelInt(Arg(a, 1)) + System.Math.Min(0L, h);
            var image = ImageSize(w, h);
            CopyPixels(surface, image, x, y, image.Width, image.Height, -x, -y);
            return ImageData(image);
        }));
        context.DefineHidden("putImageData", Fn(3, (r, a) => {
            var surface = BitmapOf(r, "CanvasRenderingContext2D");
            if (a.Length < 3) throw CLASSNAME.ThrowError("TypeError", "ImageData destination required");
            var image = BitmapOf(Arg(a, 0), "ImageData");
            if (a.Length > 3 && a.Length < 7) throw CLASSNAME.ThrowError("TypeError", "Incomplete ImageData dirty rectangle");
            bool dirty = a.Length >= 7;
            CopyPixels(image, surface, dirty ? PixelInt(a[3]) : 0, dirty ? PixelInt(a[4]) : 0,
                dirty ? PixelInt(a[5]) : image.Width, dirty ? PixelInt(a[6]) : image.Height,
                PixelInt(Arg(a, 1)), PixelInt(Arg(a, 2)));
            return CLASSNAME.Undefined;
        }));
        context.DefineHidden("clearRect", Fn(4, (r, a) => {
            var surface = BitmapOf(r, "CanvasRenderingContext2D");
            if (a.Length < 4) throw CLASSNAME.ThrowError("TypeError", "Canvas rectangle required");
            CopyPixels(null, surface, PixelInt(Arg(a, 0)), PixelInt(Arg(a, 1)), PixelInt(Arg(a, 2)), PixelInt(Arg(a, 3)), 0, 0);
            return CLASSNAME.Undefined;
        }));
        return context;
    }
'''
