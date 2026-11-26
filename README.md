# Plugin for RadioFrance podcast

RadioFrance moved away from `rss` based podcast toward a proprietary application and web-based environment. Justification is protection of authors rights.

This add-on try to provide back accesses to those podcast on Kodi.

# Live radio: rewind, back / forward

The web player rewinds a live radio (its buttons are 15 s back and 30 s forward). The add-on does the same:

- **Station context menu** (`C` / long press on a live radio in the list): *Rewind 5 minutes / 15 minutes / 1 hour*.
- **Back / forward while it plays** (optional): copy `resources/keymaps/plugin.audio.radiofrance.xml` into
  `<kodi userdata>/keymaps/` and restart Kodi. In the full screen audio window, Left / Right then go 15 s back /
  30 s forward in a live Radio France stream (the stream is reopened at the new offset, so expect a second of
  buffering, as on the web). For anything else that is playing the keys keep Kodi's own skip, so other content
  is not affected. The steps are the numbers in that file.

# Copyrights & Licence

- Copyrights (c): Baptiste Fouques 2024
- Licence: GPLv3 (see Licence.txt)
- Based for starter on https://github.com/zag2me/plugin.audio.example


    > This program is free software: you can redistribute it and/or modify it under the terms of the GNU General Public License as published by the Free Software Foundation, either version 3 of the License, or (at your option) any later version.
    >
    > This program is distributed in the hope that it will be useful, but WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the GNU General Public License for more details.
    >
    > You should have received a copy of the GNU General Public License along with this program. If not, see <https://www.gnu.org/licenses/>.

