import { getOptionalAccessToken } from "@/lib/get-optional-access-token";

/**
 * Fetch a file from vcell-ai's backend and save it in the browser.
 *
 * Downloads go through the backend instead of linking straight to VCell, so a
 * signed-in user's token travels with the request (their private models
 * download too), and the frontend holds no VCell address. A plain link can't
 * carry an Authorization header, hence fetch + blob.
 *
 * @param path path on the backend API, e.g. `/biomodel/123/download/vcml`
 * @throws Error with the backend's message when the download fails
 */
export async function downloadFromApi(path: string): Promise<void> {
  const token = await getOptionalAccessToken();
  const res = await fetch(`${process.env.NEXT_PUBLIC_API_URL}${path}`, {
    headers: token ? { Authorization: `Bearer ${token}` } : undefined,
  });
  if (!res.ok) {
    let detail = `Download failed (${res.status})`;
    try {
      const body = await res.json();
      if (body?.detail) detail = body.detail;
    } catch {
      // not JSON: keep the status
    }
    throw new Error(detail);
  }

  const disposition = res.headers.get("content-disposition") ?? "";
  const match = /filename="([^"]+)"/.exec(disposition);
  const fileName = match?.[1] ?? path.split("/").pop() ?? "download";

  const url = URL.createObjectURL(await res.blob());
  const link = document.createElement("a");
  link.href = url;
  link.download = fileName;
  document.body.appendChild(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(url);
}

/** Path of a biomodel file download on the backend API. */
export function biomodelDownloadPath(
  biomodelId: string,
  format: "vcml" | "sbml" | "bngl",
  appName?: string,
): string {
  const query = appName ? `?appname=${encodeURIComponent(appName)}` : "";
  return `/biomodel/${biomodelId}/download/${format}${query}`;
}
