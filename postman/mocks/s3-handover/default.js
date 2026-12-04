// Narrow S3 media/retention wire contract; no AWS authentication emulator.
const http = require('http');
const etag = '"098f6bcd4621d373cade4e832627b4f6"';
const version = 'source-version-1';
const retention = new Map();
http.createServer((req, res) => {
  const url = new URL(req.url, 'http://localhost');
  const path = url.pathname;
  const error = (status, code) => {
    res.writeHead(status, {'Content-Type': 'application/xml'});
    res.end(`<Error><Code>${code}</Code><Message>Synthetic local test</Message></Error>`);
  };
  if (req.method === 'GET' && url.searchParams.has('versions')) {
    const prefix = url.searchParams.get('prefix');
    if (prefix.includes('/unavailable/')) return error(503, 'ServiceUnavailable');
    const key = prefix + 'file.mp4';
    if (!retention.has(key)) retention.set(key, {versions: ['v1', 'null'], markers: ['marker']});
    const state = retention.get(key);
    res.writeHead(200, {'Content-Type': 'application/xml'});
    return res.end('<ListVersionsResult><IsTruncated>false</IsTruncated>' +
      state.versions.map(v => `<Version><Key>${key}</Key><VersionId>${v}</VersionId></Version>`).join('') +
      state.markers.map(v => `<DeleteMarker><Key>${key}</Key><VersionId>${v}</VersionId></DeleteMarker>`).join('') + '</ListVersionsResult>');
  }
  if (req.method === 'POST' && url.searchParams.has('delete')) {
    let body = '';
    req.on('data', chunk => { body += chunk; });
    req.on('end', () => {
      res.writeHead(200, {'Content-Type': 'application/xml'});
      if (body.includes('/retention-partial/')) {
        return res.end('<DeleteResult><Error><Code>AccessDenied</Code><Key>synthetic-file</Key></Error></DeleteResult>');
      }
      for (const object of body.matchAll(/<Object>([\s\S]*?)<\/Object>/g)) {
        const key = object[1].match(/<Key>(.*?)<\/Key>/)?.[1];
        const id = object[1].match(/<VersionId>(.*?)<\/VersionId>/)?.[1];
        const state = retention.get(key);
        if (state) {
          state.versions = state.versions.filter(v => v !== id);
          state.markers = state.markers.filter(v => v !== id);
        }
      }
      res.end('<DeleteResult/>');
    });
    return;
  }
  if (path.includes('/missing/')) return error(404, 'NoSuchKey');
  if (path.includes('/unavailable/')) return error(503, 'ServiceUnavailable');
  if (req.method === 'HEAD') {
    res.writeHead(200, {'Content-Length': '4', ETag: etag, 'x-amz-version-id': version});
    return res.end();
  }
  if (req.method === 'GET') {
    if (req.headers['if-match'] !== etag) return error(412, 'PreconditionFailed');
    res.writeHead(200, {'Content-Type': 'video/mp4', 'Content-Length': '4', ETag: etag});
    return res.end('test');
  }
  if (req.method === 'PUT' && req.headers['x-amz-copy-source']) {
    if (req.headers['x-amz-copy-source-if-match'] !== etag) return error(412, 'PreconditionFailed');
    if (!decodeURIComponent(req.headers['x-amz-copy-source']).includes('versionId=' + version)) {
      return error(412, 'PreconditionFailed');
    }
    res.writeHead(200, {'Content-Type': 'application/xml', 'x-amz-version-id': 'final-version-1'});
    return res.end(`<CopyObjectResult><ETag>${etag}</ETag><LastModified>2026-11-24T00:00:00Z</LastModified></CopyObjectResult>`);
  }
  return error(501, 'NotImplemented');
}).listen(process.env.PORT || 4500);
