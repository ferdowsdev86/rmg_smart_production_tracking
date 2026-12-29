import { Html5Qrcode } from "html5-qrcode";

/**
 * Read a QR code / barcode out of a still photo.
 *
 * The way in when the live camera cannot be used: a photo taken through the
 * phone's own camera app (<input type="file" capture>) needs no camera
 * permission for the site, and works on a plain-HTTP address too.
 */

// the first try is on a small copy — a 12 MP photo is slow to decode and the
// label is rarely that small; the second try keeps more of the detail
const FIRST_EDGE = 1600;
const LAST_EDGE = 3000;

async function load(file) {
  if (typeof createImageBitmap === "function") {
    try {
      return await createImageBitmap(file);
    } catch (e) {
      /* fall through to <img> */
    }
  }
  return new Promise((resolve, reject) => {
    const url = URL.createObjectURL(file);
    const img = new Image();
    img.onload = () => {
      URL.revokeObjectURL(url);
      resolve(img);
    };
    img.onerror = () => {
      URL.revokeObjectURL(url);
      reject(new Error("not-an-image"));
    };
    img.src = url;
  });
}

async function resized(source, edge) {
  const k = Math.min(1, edge / Math.max(source.width, source.height));
  const canvas = document.createElement("canvas");
  canvas.width = Math.max(1, Math.round(source.width * k));
  canvas.height = Math.max(1, Math.round(source.height * k));
  canvas.getContext("2d").drawImage(source, 0, 0, canvas.width, canvas.height);
  const blob = await new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", 0.92));
  if (!blob) throw new Error("not-an-image");
  return new File([blob], "scan.jpg", { type: "image/jpeg" });
}

/** The sizes (long edge, px) a photo is tried at. */
function photoSizes(longEdge) {
  if (longEdge <= FIRST_EDGE) return [longEdge];
  return [FIRST_EDGE, Math.min(longEdge, LAST_EDGE)];
}

/**
 * @param file      the photo
 * @param regionId  id of an element in the page html5-qrcode may draw into
 *                  (it can be hidden)
 * @returns the decoded text; throws Error("no-code") when nothing is found
 */
export async function decodePhoto(file, regionId) {
  const source = await load(file);
  const reader = new Html5Qrcode(regionId, { verbose: false });
  try {
    for (const edge of photoSizes(Math.max(source.width, source.height))) {
      try {
        const text = await reader.scanFile(await resized(source, edge), false);
        if (text && text.trim()) return text.trim();
      } catch (e) {
        /* nothing found at this size — try the next */
      }
    }
  } finally {
    try {
      reader.clear();
    } catch (e) {
      /* nothing to clean */
    }
    if (typeof source.close === "function") source.close();
  }
  throw new Error("no-code");
}
