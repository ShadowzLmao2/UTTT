// The app shows a copy of the web version: docs/ -> mobile/www/.
const fs = require("fs"), path = require("path");
const from = path.join(__dirname, "..", "docs"), to = path.join(__dirname, "www");
fs.rmSync(to, { recursive: true, force: true });
fs.cpSync(from, to, { recursive: true });
console.log("Copied docs to mobile/www");
