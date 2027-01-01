// Puts the temperature reader (native/android) into the Android project made by `cap add android`.
// iOS needs a few clicks in Xcode instead: see MOBILE.md.
const fs = require("fs"), path = require("path");
const { appId } = require("./capacitor.config.json");
const project = path.join(__dirname, "android");
if (!fs.existsSync(project)) {
  console.log("No android folder yet. Run: npx cap add android");
  process.exit(1);
}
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
