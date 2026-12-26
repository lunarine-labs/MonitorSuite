export class RequestError extends Error {
  constructor(message, status = 400) {
    super(message);
    this.status = status;
    // Only explicitly authored request errors may expose a message in Hub responses.
    this.publicMessage = message;
  }
}

export async function readRequestBody(req, limit) {
  if (Number(req.headers["content-length"]) > limit) {
    throw new RequestError("请求内容过大", 413);
  }

  const chunks = [];
  let size = 0;
  // Keep the socket open on overflow so the handler can send a 413 and close it.
  for await (const chunk of req.iterator({ destroyOnReturn: false })) {
    size += chunk.length;
    if (size > limit) throw new RequestError("请求内容过大", 413);
    chunks.push(chunk);
  }
  return size ? Buffer.concat(chunks, size) : undefined;
}
