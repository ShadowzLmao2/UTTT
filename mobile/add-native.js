// Adds what `cap add` does not: the uttt:// link scheme, and the Android temperature reader
// (native/android). The iOS reader needs a few clicks in Xcode instead: see MOBILE.md.
const fs = require("fs"), path = require("path");
const { appId } = require("./capacitor.config.json");
const SCHEME = "uttt";

// Edit a project file once. `mark` is text that shows the edit is there already.
function patch(file, mark, find, put, byHand) {
  if (!fs.existsSync(file)) return console.log(`Not found: ${file}. ${byHand}`);
  const text = fs.readFileSync(file, "utf8");
  if (text.includes(mark)) return;
  if (!find.test(text)) return console.log(byHand);
  fs.writeFileSync(file, text.replace(find, put));
  console.log(`${SCHEME}:// links added to ${path.basename(file)}`);
}

function android(project) {
  const to = path.join(project, "app", "src", "main", "java", ...appId.split("."));
  const main = path.join(to, "MainActivity.java");
  const now = fs.existsSync(main) ? fs.readFileSync(main, "utf8") : "";
  const untouched = !now || now.includes("ThermalPlugin") || /class MainActivity extends BridgeActivity\s*\{\s*\}/.test(now);
  fs.mkdirSync(to, { recursive: true });
  for (const name of ["ThermalPlugin.java", "MainActivity.java"]) {
    if (name === "MainActivity.java" && !untouched) {
      console.log("MainActivity.java has your own changes: add registerPlugin(ThermalPlugin.class) to it.");
      continue;
    }
    const code = fs.readFileSync(path.join(__dirname, "native", "android", name), "utf8");
    fs.writeFileSync(path.join(to, name), code.replace(/^package .*;/m, `package ${appId};`));
  }
  console.log("Temperature reader added to the Android project");
  const filter = `
            <intent-filter>
                <action android:name="android.intent.action.VIEW" />
                <category android:name="android.intent.category.DEFAULT" />
                <category android:name="android.intent.category.BROWSABLE" />
                <data android:scheme="${SCHEME}" />
            </intent-filter>
`;
  patch(path.join(project, "app", "src", "main", "AndroidManifest.xml"), `android:scheme="${SCHEME}"`,
        /(?=[ \t]*<\/activity>)/, filter,
        `Add an intent-filter for the ${SCHEME} scheme to MainActivity in AndroidManifest.xml.`);
}

function ios(project) {
  const types = `\t<key>CFBundleURLTypes</key>
\t<array>
\t\t<dict>
\t\t\t<key>CFBundleURLName</key>
\t\t\t<string>${appId}</string>
\t\t\t<key>CFBundleURLSchemes</key>
\t\t\t<array>
\t\t\t\t<string>${SCHEME}</string>
\t\t\t</array>
\t\t</dict>
\t</array>
`;
  patch(path.join(project, "App", "App", "Info.plist"), "CFBundleURLTypes",
        /(?=<\/dict>\s*<\/plist>)/, types, `Add the ${SCHEME} URL scheme to Info.plist.`);
}

let found = false;
for (const [name, add] of [["android", android], ["ios", ios]]) {
  const project = path.join(__dirname, name);
  if (fs.existsSync(project)) { found = true; add(project); }
}
if (!found) {
  console.log("No android or ios folder yet. Run: npx cap add android (or ios)");
  process.exit(1);
}
