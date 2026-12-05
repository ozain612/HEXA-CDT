import { execFileSync } from "node:child_process";
import { copyFileSync, existsSync, mkdirSync } from "node:fs";
import { homedir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const root = resolve(here, "..");
const cargoHome = process.env.CARGO_HOME || join(homedir(), ".cargo");
const rustc = join(
  cargoHome,
  "bin",
  process.platform === "win32" ? "rustc.exe" : "rustc",
);

if (!existsSync(rustc)) {
  throw new Error(`rustc not found at ${rustc}`);
}

const triple = execFileSync(rustc, ["--print", "host-tuple"], {
  encoding: "utf8",
}).trim();

execFileSync(
  "python",
  [
    "-m",
    "PyInstaller",
    "--noconfirm",
    "--onefile",
    "--name",
    "backend-spike",
    "--distpath",
    join(root, "backend", "dist"),
    "--workpath",
    join(root, "backend", "build"),
    "--specpath",
    join(root, "backend"),
    "--paths",
    root,
    join(root, "backend", "main.py"),
  ],
  { cwd: root, stdio: "inherit" },
);

const extension = process.platform === "win32" ? ".exe" : "";
const source = join(root, "backend", "dist", `backend-spike${extension}`);
const destinationDir = join(root, "ui", "src-tauri", "binaries");
const destination = join(destinationDir, `backend-spike-${triple}${extension}`);

mkdirSync(destinationDir, { recursive: true });
copyFileSync(source, destination);
console.log(`Sidecar copied to ${destination}`);
