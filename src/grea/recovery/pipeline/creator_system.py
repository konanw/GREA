"""System APIs provided by the native Creator package hosts."""

COMMON = {
    'isNative', 'isBrowser', 'isMobile', 'isLittleEndian', 'platform', 'os', 'osVersion', 'osMainVersion',
    'language', 'languageCode', 'browserType', 'browserVersion', 'capabilities', 'windowPixelResolution',
    'NetworkType', 'NetworkType.NONE', 'NetworkType.LAN', 'NetworkType.WWAN',
    'getNetworkType', 'getBatteryLevel', 'now', 'getSafeAreaRect', 'isObjectValid', 'garbageCollect', 'openURL', 'dump',
}


def bindings(baseline):
    names = COMMON
    if baseline == '38':
        from grea.recovery.code.js.code_host_storage import STORAGE_MEMBERS
        names = names | {'Feature', 'OS', 'Platform', 'Language', 'BrowserType', 'hasFeature',
                         'localStorage', *('localStorage.' + member for member in STORAGE_MEMBERS)}
    return {'cc.sys.' + name for name in names} | {'cc.sys', 'performance', 'performance.now', 'performance.timeOrigin'}


def templates(baseline):
    return 'CreatorSystem.cs', 'Creator' + baseline + 'System.cs'
