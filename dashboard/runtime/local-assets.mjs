import { existsSync } from "node:fs";
import path from "node:path";

export function localAssetPath(projectRoot, filename) {
  const local = path.join(projectRoot, "private-assets", filename);
  if (existsSync(local)) return local;
  return filename === "background-music.flac"
    ? path.join(projectRoot, "release-assets", filename)
    : path.join(projectRoot, "public", "robin-pet-line.png");
}
