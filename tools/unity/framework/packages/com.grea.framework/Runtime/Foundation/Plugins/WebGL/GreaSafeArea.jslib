mergeInto(LibraryManager.library, {
    // The platform is asked once and again when the window changes: C# reads the area in every frame.
    $greaScreen: {
        shares: null,
        read: function () {
            var asked = wx.getWindowInfo ? wx.getWindowInfo() : wx.getSystemInfoSync();
            var device = wx.getDeviceInfo ? wx.getDeviceInfo() : asked;
            var width = asked.windowWidth, height = asked.windowHeight, safe = asked.safeArea;
            if (!(width > 0 && height > 0)) return;
            var area = safe && safe.width > 0 && safe.height > 0 ? [safe.left, safe.top, safe.right, safe.bottom] : [0, 0, width, height];
            // On a computer the buttons are in the title bar, outside the game, although a place is reported for them.
            var isPhone = device.platform !== 'windows' && device.platform !== 'mac';
            if (isPhone && height > width && wx.getMenuButtonBoundingClientRect) {
                var buttons = wx.getMenuButtonBoundingClientRect();
                if (buttons && buttons.bottom > 0) area[1] = Math.max(area[1], buttons.bottom + 6);
            }
            greaScreen.shares = [area[0] / width, 1 - area[3] / height, area[2] / width, 1 - area[1] / height].map(function (share) {
                return Math.min(1, Math.max(0, share));
            });
        },
        start: function () {
            var attempt = function () {
                try {
                    greaScreen.read();
                } catch (problem) {
                    console.warn('Grea: the safe area is not known: ' + (problem && (problem.errMsg || problem.message)));
                }
            };
            greaScreen.shares = [0, 0, 1, 1];
            attempt();
            if (wx.onWindowResize) wx.onWindowResize(attempt);
        }
    },
    GreaSafeArea__deps: ['$greaScreen'],
    GreaSafeArea: function (shares, count) {
        if (typeof wx === 'undefined' || !(wx.getWindowInfo || wx.getSystemInfoSync)) return 0;
        if (!greaScreen.shares) greaScreen.start();
        for (var i = 0; i < count; i++) HEAPF32[(shares >> 2) + i] = greaScreen.shares[i];
        return 1;
    }
});
