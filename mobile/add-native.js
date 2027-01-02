// Adds what `cap add` does not: the uttt:// link scheme, Android App Links for the website, and the
// Android temperature reader (native/android). The iOS reader needs a few clicks in Xcode instead: see MOBILE.md.
const fs = require("fs"), os = require("os"), path = require("path");
const { execFileSync } = require("child_process");
const { appId } = require("./capacitor.config.json");
const SCHEME = "uttt";
// website links under this address open the app
const HOST = "shadowzlmao2.github.io", PATH = "/UTTT/";

// Edit a project file once. `mark` is text that shows the edit is there already.
function patch(file, mark, find, put, byHand) {
  if (!fs.existsSync(file)) return console.log(`Not found: ${file}. ${byHand}`);
  const text = fs.readFileSync(file, "utf8");
  if (text.includes(mark)) return;
  if (!find.test(text)) return console.log(byHand);
  fs.writeFileSync(file, text.replace(find, put));
  console.log(`Links added to ${path.basename(file)}`);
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
  const web = `
            <intent-filter android:autoVerify="true">
                <action android:name="android.intent.action.VIEW" />
                <category android:name="android.intent.category.DEFAULT" />
                <category android:name="android.intent.category.BROWSABLE" />
                <data android:scheme="https" android:host="${HOST}" android:pathPrefix="${PATH}" />
            </intent-filter>
`;
  patch(path.join(project, "app", "src", "main", "AndroidManifest.xml"), `android:host="${HOST}"`,
        /(?=[ \t]*<\/activity>)/, web,
        `Add an autoVerify intent-filter for https://${HOST}${PATH} to MainActivity in AndroidManifest.xml.`);
  assetLinks();
}

// Android only opens website links in the app if the website names the app's signing key.
// That file goes at the top of the domain, so it is written to site-root/ for you to upload.
function assetLinks() {
  const keystore = path.join(os.homedir(), ".android", "debug.keystore");
  const later = "Build the app once in Android Studio, then run `npm run android` again.";
  if (!fs.existsSync(keystore)) return console.log(`No signing key yet. ${later}`);
  const tools = [process.env.JAVA_HOME && path.join(process.env.JAVA_HOME, "bin", "keytool"), "keytool",
    path.join(process.env.ProgramFiles || "C:\\Program Files", "Android", "Android Studio", "jbr", "bin", "keytool"),
    "/Applications/Android Studio.app/Contents/jbr/Contents/Home/bin/keytool"];
  let print = null;
  for (const tool of tools.filter(Boolean)) {
    try {
      print = execFileSync(tool, ["-list", "-v", "-keystore", keystore, "-alias", "androiddebugkey",
                                  "-storepass", "android"], { encoding: "utf8", stdio: ["ignore", "pipe", "ignore"] })
        .match(/SHA256:\s*([0-9A-F]{2}(?::[0-9A-F]{2}){31})/);
    } catch { continue; }
    if (print) break;
  }
  if (!print) return console.log("keytool was not found, so site-root/ was not written. Set JAVA_HOME and try again.");
  const root = path.join(__dirname, "site-root");
  fs.mkdirSync(path.join(root, ".well-known"), { recursive: true });
  fs.writeFileSync(path.join(root, ".nojekyll"), "");     // or Pages hides .well-known
  fs.writeFileSync(path.join(root, ".well-known", "assetlinks.json"), JSON.stringify([{
    relation: ["delegate_permission/common.handle_all_urls"],
    target: { namespace: "android_app", package_name: appId, sha256_cert_fingerprints: [print[1]] },
  }], null, 2) + "\n");
  console.log("Wrote site-root/ (see MOBILE.md, Links that open the app)");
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
