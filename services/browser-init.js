// Chromium has no network. Route page loads through the owner's temporary relay.
const http = require('node:http');

exports.default = async ({ page }) => {
  await page.context().route('**/*', async route => {
    const req = route.request();
    const type = req.resourceType();
    if (req.method() !== 'GET' || !['document', 'stylesheet', 'script', 'image', 'font'].includes(type))
      return route.abort();
    try {
      const response = await new Promise((resolve, reject) => {
        http.get({socketPath: '/browser/resource.sock', path: '/?url=' +
          encodeURIComponent(req.url()) + '&kind=' + type}, resolve).on('error', reject);
      });
      const chunks = [];
      for await (const chunk of response) chunks.push(chunk);
      if (response.statusCode !== 200) return route.abort();
      await route.fulfill({body: Buffer.concat(chunks), contentType: response.headers['content-type']});
    } catch {
      await route.abort().catch(() => {});
    }
  });
};
