import { strToU8, zipSync } from "fflate";

export function zipFile(parts: string[], name: string) {
  const zip = zipSync({ "Main.java": strToU8(parts.join("")) });
  return new File([new Uint8Array(zip)], name, { type: "application/zip" });
}
