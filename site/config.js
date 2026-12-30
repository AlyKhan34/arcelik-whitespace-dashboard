/* Chat backend (phase 3). The URL is public; there is no key or password in the page.
   Set by hand after `terraform apply` (output function_url), then rebuild the dashboard. */
window.WS_CHAT_CONFIG = {
  url: 'https://pzgvibuus5udxqpldgo7lk52fe0xzegu.lambda-url.eu-north-1.on.aws/',
  maxQuestion: 500,
  maxHistory: 10,
};
