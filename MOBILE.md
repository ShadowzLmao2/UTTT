# Mobile app

There are two ways to get the game onto a phone as an app.

## 1. Install the web version (works now)

Put `docs` online with GitHub Pages (see the README), open the address on the phone, then use
**Add to Home Screen** (iPhone: in Safari's share menu) or **Install app** (Android Chrome).
It has its own icon, opens full screen and works offline. You never download it again: when the
website has a newer version, a **New version: tap to update** button appears under the board.

## 2. A real Android or iOS app (prepared, not built yet)

`mobile/` wraps the same page with [Capacitor](https://capacitorjs.com) 8. It needs Node 22 or
newer, plus Android Studio (2025.2.1 or newer) for Android, or a Mac with Xcode 26 or newer for iOS.

```sh
cd mobile
npm install
npx cap add android      # once; on a Mac also: npx cap add ios
npm run android          # copies the page in and opens Android Studio (or: npm run ios)
```

After changing the page or the solver: `python run/build_web.py`, then `npm run sync` in `mobile`.

### Links

A tapped invite or PC link opens the website. On a phone it then offers **Open this there**,
which hands it to the app through a `uttt://` address. Pasting a whole link into the code box
works as well. Invites shared from the app are website links, so anyone can open them.
`npm run android` / `npm run ios` register `uttt://` by themselves.

### Links that open the app (Android)

Android can open website links straight in the app, without the button. The website has to name
the app's signing key, in a file at the top of the domain:

1. Build and run the app once from Android Studio, then run `npm run android` again. It writes
   `mobile/site-root/`.
2. On GitHub, make a public repository named exactly `ShadowzLmao2.github.io`.
3. Add two files to it (Add file, Create new file; type the whole path as the name):
   `.nojekyll` (empty) and `.well-known/assetlinks.json` (copied from `site-root`).
4. In that repository: Settings, Pages, deploy from branch `main`, folder `/ (root)`.
5. When https://shadowzlmao2.github.io/.well-known/assetlinks.json shows the file, reinstall the
   app (Android checks at install).

Every link under `/UTTT/` then opens in the app, the plain website too. Links tapped in messages
and other apps do this; an address typed into the browser does not. An app built on another
computer has another key: add its fingerprint to the list in the file. The same thing on iPhone
needs a paid Apple developer account, so there the button stays.

### Your computer's solver in the app

Run `python phone.py` on the computer and type the code it prints (or paste the address) into the app's
**Computer** box under the buttons.

For iOS, after `npx cap add ios`, add to `ios/App/App/Info.plist`:

```xml
<key>NSAppTransportSecurity</key>
<dict><key>NSAllowsLocalNetworking</key><true/></dict>
<key>NSLocalNetworkUsageDescription</key>
<string>Connects to the solver on your computer.</string>
```

### Heat

The app slows its thinking as the phone heats up: fewer squares solved exactly, shallower
estimates and longer pauses. Android reports its own heat level and the battery's temperature;
iOS reports only a level. A browser can read neither, so the web version only notices when it
has become slower than earlier in the same visit (a rough guess: power saving looks the same).

- Android: `npm run android` adds the reader (`native/android`) to the project by itself.
- iOS: in Xcode, add both files in `mobile/native/ios` to the **App** target, then open
  `Main.storyboard`, select the view controller and set its class to `MainViewController`
  (module **App**).

## Still to do

- Build and try it on a real phone (neither app has been built yet, nor the heat readers compiled).
- Check the computer link on Android and iOS.
- App icon and splash screen: `npx @capacitor/assets generate` from `mobile/resources/icon.png`.
- Choose the final app ID in `mobile/capacitor.config.json` before the first store upload.
- For stores: a developer account (Google Play or Apple), screenshots and a privacy note.
