# Desktop Playground browser bridge

Lets the desktop spider stand on, jump between and web onto the visible elements of web pages (images, cards,
buttons, links, headings, list items) in Chromium browsers (Chrome, Edge, Opera, Brave).

```
content.js (page)  ->  bg.js (service worker)  ->  native host (browser/host, stdin)  ->  127.0.0.1:47811  ->  python -m desktop
```

## What it sends, and what it does not

- Sent: per visible element, an internal number, a coarse kind (image / control / link / heading / text block /
  other), and its rectangle in CSS pixels; plus the viewport size, `devicePixelRatio` and the window position.
- Not read or sent: page text, titles, URLs, attribute values, form values, passwords, cookies, history.
- The page is never modified. Nothing leaves the computer: the native host only connects to `127.0.0.1`, and the
  app's bridge only accepts loopback connections.
- Permissions: `nativeMessaging`; the content script runs on http(s) pages (Chrome shows "read and change data on
  all websites" for any content script; this one only reads layout rectangles). `file://` pages only if you enable
  "Allow access to file URLs" for the extension.
- Skipped on purpose: `video`, `iframe`, `canvas`, `embed`, `object` (moving video surfaces are not supported yet),
  elements smaller than 24 x 10 CSS px, elements covering more than 60 % of the viewport (page containers), elements
  whose top edge is off screen or covered by something else (sticky headers, pop-ups), and nested duplicates.
  Edit `CONFIG` at the top of `extension/content.js` to change these filters.

## Install (once)

1. Register the native host for your Windows user (HKCU only, no admin rights):

   ```
   python browser\install_bridge.py
   ```

   Undo with `python browser\install_bridge.py --remove`.

2. Load the extension:
   - Chrome: open `chrome://extensions`; Edge: `edge://extensions`; Opera: `opera://extensions`;
     Brave: `brave://extensions`.
   - Turn on **Developer mode**.
   - **Load unpacked** and choose the folder `browser\extension` of this repository.
   - The extension ID must be `ghhceengokpicoljheddjnjabfpenppd` (fixed by the key in `manifest.json`; the native
     host only accepts this ID).

3. Reload the tabs that were already open (content scripts only start on newly loaded pages).

## Use

1. Start the app: `python -m desktop --debug` (from the repository root).
2. Open an ordinary web page. With the debug view (also `Ctrl+Alt+D`) the page's platforms appear as cyan lines
   with `tab:id` labels; window boxes are green; web anchors red.
3. `Ctrl+Alt+S` drops the spider at the mouse cursor; `Ctrl+Alt+C` for control mode (A/D walk, Space jump,
   click/hold = web, S or Down = drop through a platform, Esc = leave).

Scrolling moves the platforms; the spider rides the one it stands on, and lets go / falls when the element is
removed or the tab is hidden.

## Troubleshooting

- App prints `browser bridge listening on 127.0.0.1:47811`. If not, another program uses the port.
- No cyan lines: check the extension is enabled and the tab was reloaded after installing; in the extension's
  "service worker" console, `Specified native messaging host not found` means step 1 was not run (or the browser
  reads another registry key).
- Lines offset from the page: report the browser, zoom level and monitor; the mapping uses the page's
  `devicePixelRatio` and the browser's page-area child window (`Chrome_RenderWidgetHostHWND`).
