"""Minimal fake Kodi modules, so that default.py / interface.py can be imported and driven without Kodi."""
import sys
import types

LOGDEBUG, LOGINFO, LOGERROR = 0, 1, 4
# values of the add-on's settings, as getSettingBool / getSettingInt return them
settings = {"iptv_enabled": False, "iptv_days_back": 3, "iptv_days_forward": 2, "iptv_interval_hours": 6, "iptv_timeshift_minutes": 55}
state = types.SimpleNamespace(logs=[], listing=[], notifications=[], ended=[], resolved=[], builtins=[], played=[],
                              properties={}, player={"file": "", "time": 0.0}, installed=False)


class FakeTag:
    def __init__(self):
        self.calls = {}

    def __getattr__(self, name):
        if name.startswith("set"):
            return lambda *args: self.calls.__setitem__(name, args)
        raise AttributeError(name)


class FakeListItem:
    def __init__(self, label="", label2="", path=None, offscreen=False):
        self.label, self.path, self.tag, self.props, self.folder = label, path, FakeTag(), {}, False
        self.offscreen = offscreen

    def setPath(self, path): self.path = path
    def addContextMenuItems(self, items): self.context_menu = list(items)
    def setIsFolder(self, value): self.folder = value
    def setArt(self, art): self.art = art
    def setProperty(self, key, value): self.props[key] = value
    def getMusicInfoTag(self, offscreen=False): return self.tag


class FakeDialog:
    def notification(self, *args): state.notifications.append(args)


class FakeWindow:
    """The Home window's properties: shared by every run of the add-on during a Kodi session."""
    def __init__(self, window_id): pass
    def setProperty(self, key, value): state.properties[key] = value
    def getProperty(self, key): return state.properties.get(key, "")


class FakePlayer:
    def isPlaying(self): return bool(state.player["file"])
    def getPlayingFile(self): return state.player["file"]
    def getPlayingItem(self): return FakeListItem("Station", path=state.player["file"])

    def getTime(self):
        if state.player["time"] is None:
            raise RuntimeError("Kodi is not playing any media file")
        return state.player["time"]

    def play(self, item="", listitem=None, windowed=False, startpos=-1):
        state.played.append((item, listitem))


def reset():
    for name in ("logs", "listing", "notifications", "ended", "resolved", "builtins", "played", "properties"):
        getattr(state, name).clear()
    state.player.update(file="", time=0.0)


def install(temp_dir="/tmp/"):
    """Idempotent: the first call installs the fakes in sys.modules, later calls only reset the state."""
    if not state.installed:
        modules = {
            "xbmc": types.SimpleNamespace(LOGDEBUG=LOGDEBUG, LOGINFO=LOGINFO, LOGERROR=LOGERROR,
                                          log=lambda message, level=LOGINFO: state.logs.append((level, message)),
                                          executebuiltin=lambda command: state.builtins.append(command), Player=FakePlayer),
            "xbmcvfs": types.SimpleNamespace(translatePath=lambda path: temp_dir),
            "xbmcaddon": types.SimpleNamespace(Addon=lambda: types.SimpleNamespace(
                getLocalizedString=lambda i: f"<str {i}>", getSettingBool=lambda key: bool(settings[key]), getSettingInt=lambda key: int(settings[key]))),
            "xbmcgui": types.SimpleNamespace(ListItem=FakeListItem, Dialog=FakeDialog, Window=FakeWindow,
                                             NOTIFICATION_ERROR="error", NOTIFICATION_INFO="info"),
            "xbmcplugin": types.SimpleNamespace(
                setContent=lambda handle, content: None,
                addDirectoryItems=lambda handle, items, count: state.listing.extend(items),
                endOfDirectory=lambda handle, succeeded=True: state.ended.append(succeeded),
                setResolvedUrl=lambda handle, ok, listitem=None: state.resolved.append((ok, getattr(listitem, "path", None)))),
        }
        for name, module in modules.items():
            sys.modules[name] = module
        sys.argv = ["plugin://plugin.audio.radiofrance/", "1", ""]
        state.installed = True
    reset()
    return state
