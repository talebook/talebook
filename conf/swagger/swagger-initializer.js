window.onload = function () {
  const contents = import('./api-contents.js');
  window.ui = SwaggerUIBundle({
    url: './definition.yaml',
    dom_id: '#swagger-ui',
    deepLinking: true,
    filter: true,
    docExpansion: 'none',
    supportedSubmitMethods: [],
    validatorUrl: null,
    onComplete: () => contents.then(({ addContents }) => addContents()),
  });
};
