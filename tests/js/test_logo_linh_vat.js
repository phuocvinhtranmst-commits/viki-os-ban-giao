/* Logo, favicon và linh vật mặc định của Viki (King AI): nhân vật Viki vương miện vàng & ngọc lục bảo.

       node tests/js/test_logo_linh_vat.js

   KHÔNG dùng ký tự em dash. */
const fs = require("fs");
const path = require("path");
const ROOT = path.resolve(__dirname, "..", "..");
const read = (p) => fs.readFileSync(path.join(ROOT, p), "utf8");
const fails = [];
function check(name, cond, extra) {
  console.log((cond ? "ok   " : "FAIL ") + name + (cond || extra === undefined ? "" : "  [" + extra + "]"));
  if (!cond) fails.push(name);
}

const pet = read("dashboard/pet.js");
const svg = read("dashboard/logo.svg");

check("linh vật mặc định bật khuôn mặt Viki (customShape: false)", /var MAC_DINH = \{[^}]*customShape: false/.test(pet));
check("linh vật mặc định dùng bảng màu king", /var MAC_DINH = \{[^}]*palette: "king"/.test(pet));
check("nút Đặt lại trả về đúng nhân vật Viki và bảng màu king",
  /P\.setCfg\(\{ customShape: false, shape: "star", palette: "king",/.test(read("dashboard/console.js")));
check("pet.js nạp ảnh chân dung mặt kính 3D Viki trong suốt", /\/static\/logos\/viki-(?:full|head)(?:-blank)?\.png/.test(pet));
check("logo.svg mang sắc Ngọc lục bảo & Vương miện vàng của Viki",
  svg.includes("#063C2C") && svg.includes("#F5B841") && svg.includes("#FFC965"));

// Các PNG phải là ảnh vuông đúng cỡ có kênh RGBA (kieuMau === 6).
for (const [ten, px] of [["logo.png", 512], ["icon-512.png", 512], ["icon-192.png", 192], ["favicon.png", 64], ["tab-icon.png", 128], ["logos/viki-full.png", 512], ["logos/viki-full-blank.png", 512]]) {
  const b = fs.readFileSync(path.join(ROOT, "dashboard", ten));
  const w = b.readUInt32BE(16), h = b.readUInt32BE(20), kieuMau = b[25];
  check(ten + " là PNG " + px + "x" + px + " có kênh trong suốt", b.toString("latin1", 1, 4) === "PNG" && w === px && h === px && kieuMau === 6,
    w + "x" + h + " kieu " + kieuMau);
}

console.log(fails.length ? "\nFAIL: " + fails.join(", ") : "\nTat ca OK");
process.exit(fails.length ? 1 : 0);
