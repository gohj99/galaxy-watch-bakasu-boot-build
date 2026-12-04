const generateButton = document.querySelector('#generate-button');
const regenerateButton = document.querySelector('#regenerate-button');
const downloadButton = document.querySelector('#download-button');
const emptyState = document.querySelector('#empty-state');
const keyOutput = document.querySelector('#key-output');
const errorState = document.querySelector('#error-state');
const status = document.querySelector('#generation-status');
const privateOutput = document.querySelector('#private-output');
const publicOutput = document.querySelector('#public-output');

const translations = {
  zh: {
    brandAria: '返回 galaxy-watch-bakasu-boot-build 项目说明', guideAria: '使用流程', brandSubtitle: 'BakaSU boot build', localBadge: '仅在本机浏览器运行',
    eyebrow: 'AVB SIGNING TOOL / 本地工具', pageTitle: '生成你的 signing key', introCopy: '为 galaxy-watch-bakasu-boot-build 的 GitHub Actions 构建生成一对 RSA-4096 密钥。私钥不会离开此页面所在的浏览器，生成后请立即保存两份 Base64 文本。',
    quickStart: 'QUICK START', quickStartTitle: '三步完成配置', stepGenerateTitle: '生成密钥', stepGenerateCopy: '浏览器本地创建 RSA-4096 密钥对。', stepSaveTitle: '保存 Base64', stepSaveCopy: '分别复制私钥和公钥，放到安全位置。', stepGithubTitle: '添加 GitHub Secret', stepGithubCopy: '只把私钥 Base64 放入本仓库的 Actions Secret。',
    safetyTitle: '私钥只显示一次', safetyCopy: '不要把私钥提交到 Git、发到聊天或上传到第三方网站。刷新页面后无法恢复。', keyMaterial: 'KEY MATERIAL', keyPairTitle: 'RSA-4096 key pair', emptyTitle: '准备生成安全密钥', emptyCopy: '密钥会由 Web Crypto API 在本机随机生成，不会发送网络请求。',
    generateButton: '生成 RSA-4096 密钥', generatingButton: '正在生成 4096 位密钥…', generatingStatus: '正在使用 Web Crypto API 生成随机密钥，通常需要几秒钟。', successTitle: '密钥已在本机生成', successCopy: '请先复制或下载，再离开此页面。', privateLabel: 'PRIVATE KEY', privateFormat: 'Base64(PEM) · 只添加到 GitHub Secret', copyPrivate: '复制私钥', privateHint: '名称：<code>AVB_PRIVATE_KEY_B64</code> · 不要公开、提交或上传。',
    publicLabel: 'PUBLIC KEY', publicFormat: 'Base64(PEM) · 可用于公开备份', copyPublic: '复制公钥', publicHint: '公钥不能替代 GitHub Secret 中的私钥；建议和私钥分开保存。', downloadButton: '下载密钥备份', regenerateButton: '重新生成', githubKicker: 'GITHUB ACTIONS', githubTitle: '把私钥添加到仓库 Secret', githubIntro: '完成生成后，在你的 galaxy-watch-bakasu-boot-build Fork 仓库中按下面路径创建 Secret。GitHub 会在日志中自动隐藏 Secret 的值。',
    githubStep1Title: '打开仓库设置', githubStep1Copy: '进入你的 Fork 仓库，点击 <b>Settings</b>。', githubStep2Title: '进入 Actions secrets', githubStep2Copy: '选择 <b>Secrets and variables → Actions</b>，点击 <b>New repository secret</b>。', githubStep3Title: '填写 Secret', githubStep3Copy: 'Name 填 <code>AVB_PRIVATE_KEY_B64</code>，Value 粘贴上方的<strong>私钥 Base64</strong>，然后保存。',
    secretTitle: '只粘贴私钥', secretCopy: '不要把公钥或 PEM 头尾单独粘贴到 Secret。这里需要的是完整的 Base64(PEM) 私钥文本。', openGithub: '打开 GitHub', footerName: 'galaxy-watch-bakasu-boot-build · signing key generator', footerPrivacy: '本页面不上传任何密钥材料', regenerateConfirm: '重新生成会让当前密钥失效。请确认你已经保存当前私钥和公钥。', copyDone: '✓ 已复制', copyFallback: '浏览器阻止了自动复制，请按 Ctrl+C（或 Cmd+C）手动复制选中的内容。', backupTitle: 'galaxy-watch-bakasu-boot-build signing key backup', backupWarning: 'Generated locally in this browser. Keep the private key secret.',
  },
  en: {
    brandAria: 'Back to the galaxy-watch-bakasu-boot-build project documentation', guideAria: 'Setup steps', brandSubtitle: 'BakaSU boot build', localBadge: 'Runs only in this browser',
    eyebrow: 'AVB SIGNING TOOL / LOCAL TOOL', pageTitle: 'Generate your signing key', introCopy: 'Create an RSA-4096 key pair for the galaxy-watch-bakasu-boot-build GitHub Actions build. The private key stays in this browser; save both Base64 values immediately.',
    quickStart: 'QUICK START', quickStartTitle: 'Complete setup in three steps', stepGenerateTitle: 'Generate the key', stepGenerateCopy: 'Create an RSA-4096 key pair locally in your browser.', stepSaveTitle: 'Save the Base64', stepSaveCopy: 'Copy the private and public values into secure storage.', stepGithubTitle: 'Add the GitHub Secret', stepGithubCopy: 'Put only the private-key Base64 in this repository’s Actions Secret.',
    safetyTitle: 'The private key is shown once', safetyCopy: 'Never commit it to Git, send it in chat, or upload it to a third-party site. A refresh cannot recover it.', keyMaterial: 'KEY MATERIAL', keyPairTitle: 'RSA-4096 key pair', emptyTitle: 'Ready to generate a secure key', emptyCopy: 'Web Crypto API generates the key locally with no network request.',
    generateButton: 'Generate RSA-4096 key', generatingButton: 'Generating 4096-bit key…', generatingStatus: 'Generating random key material with Web Crypto API. This can take a few seconds.', successTitle: 'Key generated locally', successCopy: 'Copy or download both values before leaving this page.', privateLabel: 'PRIVATE KEY', privateFormat: 'Base64(PEM) · add only to GitHub Secret', copyPrivate: 'Copy private key', privateHint: 'Name: <code>AVB_PRIVATE_KEY_B64</code> · never publish, commit, or upload it.',
    publicLabel: 'PUBLIC KEY', publicFormat: 'Base64(PEM) · safe for a public backup', copyPublic: 'Copy public key', publicHint: 'The public key cannot replace the private key in GitHub Secret; store them separately.', downloadButton: 'Download key backup', regenerateButton: 'Generate again', githubKicker: 'GITHUB ACTIONS', githubTitle: 'Add the private key to repository Secret', githubIntro: 'After generating, create the Secret in your galaxy-watch-bakasu-boot-build Fork using the path below. GitHub masks Secret values in logs.',
    githubStep1Title: 'Open repository settings', githubStep1Copy: 'Open your Fork repository and click <b>Settings</b>.', githubStep2Title: 'Open Actions secrets', githubStep2Copy: 'Choose <b>Secrets and variables → Actions</b>, then click <b>New repository secret</b>.', githubStep3Title: 'Fill in the Secret', githubStep3Copy: 'Set Name to <code>AVB_PRIVATE_KEY_B64</code>, paste the <strong>private-key Base64</strong> into Value, then save.',
    secretTitle: 'Paste the private key only', secretCopy: 'Do not paste the public key or PEM headers separately. This field needs the complete Base64(PEM) private-key text.', openGithub: 'Open GitHub', footerName: 'galaxy-watch-bakasu-boot-build · signing key generator', footerPrivacy: 'No key material is uploaded by this page', regenerateConfirm: 'Generating again invalidates the current key. Confirm that you have saved the current private and public values.', copyDone: '✓ Copied', copyFallback: 'Automatic copy was blocked. Press Ctrl+C (or Cmd+C) to copy the selected text manually.', backupTitle: 'galaxy-watch-bakasu-boot-build signing key backup', backupWarning: 'Generated locally in this browser. Keep the private key secret.',
  },
};

const savedLanguage = localStorage.getItem('gw-bakasu-key-language');
const browserLanguage = (navigator.language || navigator.userLanguage || '').toLowerCase();
// Use the browser locale only on the first visit; a manual choice wins afterward.
let currentLanguage = savedLanguage || (browserLanguage.startsWith('en') ? 'en' : 'zh');
let keyMaterial = null;
let isGenerating = false;

function t(key) { return translations[currentLanguage][key] || translations.en[key] || key; }

function applyLanguage(language) {
  currentLanguage = language === 'en' ? 'en' : 'zh';
  localStorage.setItem('gw-bakasu-key-language', currentLanguage);
  document.documentElement.lang = currentLanguage === 'en' ? 'en' : 'zh-CN';
  document.title = currentLanguage === 'en' ? 'Signing key generator | galaxy-watch-bakasu-boot-build' : '签名密钥生成器 | galaxy-watch-bakasu-boot-build';
  document.querySelectorAll('[data-i18n]').forEach((element) => { element.innerHTML = t(element.dataset.i18n); });
  document.querySelectorAll('[data-i18n-aria]').forEach((element) => { element.setAttribute('aria-label', t(element.dataset.i18nAria)); });
  document.querySelector('.brand').href = currentLanguage === 'en' ? '../README.md' : '../README_zh-CN.md';
  document.querySelectorAll('[data-lang]').forEach((button) => { button.classList.toggle('is-selected', button.dataset.lang === currentLanguage); });
  if (isGenerating) {
    generateButton.innerHTML = `<span class="spinner" aria-hidden="true"></span><span class="button-label">${t('generatingButton')}</span>`;
    status.textContent = t('generatingStatus');
  } else if (!keyMaterial) {
    generateButton.innerHTML = `<span aria-hidden="true">+</span><span class="button-label">${t('generateButton')}</span>`;
  }
}

function toBase64(bytes) {
  let binary = '';
  const chunkSize = 0x8000;
  for (let offset = 0; offset < bytes.length; offset += chunkSize) binary += String.fromCharCode(...bytes.subarray(offset, offset + chunkSize));
  return btoa(binary);
}

function pemEncode(label, bytes) {
  const base64 = toBase64(new Uint8Array(bytes)).match(/.{1,64}/g)?.join('\n') ?? '';
  return `-----BEGIN ${label}-----\n${base64}\n-----END ${label}-----\n`;
}

function base64Pem(pem) { return toBase64(new TextEncoder().encode(pem)); }

function setBusy(isBusy) {
  isGenerating = isBusy;
  generateButton.disabled = isBusy;
  regenerateButton.disabled = isBusy;
  if (isBusy) {
    generateButton.innerHTML = `<span class="spinner" aria-hidden="true"></span><span class="button-label">${t('generatingButton')}</span>`;
    status.textContent = t('generatingStatus');
  } else {
    generateButton.innerHTML = `<span aria-hidden="true">+</span><span class="button-label">${t('generateButton')}</span>`;
  }
}

async function generateKeyPair() {
  if (!window.crypto?.subtle) throw new Error(currentLanguage === 'en' ? 'This browser does not support Web Crypto API. Use a current version of Chrome, Edge, Firefox, or Safari.' : '当前浏览器不支持 Web Crypto API，请使用最新版 Chrome、Edge、Firefox 或 Safari。');
  // Use the generic RSA PKCS#1 v1.5 key type so OpenSSL/avbtool can consume
  // the exported PKCS#8 key for its raw AVB signature operation.
  return crypto.subtle.generateKey({ name: 'RSASSA-PKCS1-v1_5', modulusLength: 4096, publicExponent: new Uint8Array([1, 0, 1]), hash: 'SHA-256' }, true, ['sign', 'verify']);
}

async function renderKeyPair() {
  errorState.hidden = true;
  setBusy(true);
  try {
    const pair = await generateKeyPair();
    const [privateDer, publicDer] = await Promise.all([crypto.subtle.exportKey('pkcs8', pair.privateKey), crypto.subtle.exportKey('spki', pair.publicKey)]);
    // The workflow expects Base64 of an unencrypted PEM RSA private key.
    const privatePem = pemEncode('PRIVATE KEY', privateDer);
    const publicPem = pemEncode('PUBLIC KEY', publicDer);
    keyMaterial = { privateBase64: base64Pem(privatePem), publicBase64: base64Pem(publicPem), privatePem, publicPem };
    privateOutput.value = keyMaterial.privateBase64;
    publicOutput.value = keyMaterial.publicBase64;
    emptyState.hidden = true;
    keyOutput.hidden = false;
    status.textContent = '';
  } catch (error) {
    errorState.textContent = error instanceof Error ? error.message : (currentLanguage === 'en' ? 'Key generation failed. Try again.' : '生成密钥失败，请重试。');
    errorState.hidden = false;
    status.textContent = '';
  } finally { setBusy(false); }
}

function fallbackCopy(target) {
  target.focus();
  target.select();
  errorState.textContent = t('copyFallback');
  errorState.hidden = false;
}

function copyText(value, button) {
  const copy = navigator.clipboard?.writeText ? navigator.clipboard.writeText(value) : Promise.reject(new Error('clipboard unavailable'));
  copy.then(() => {
    const original = button.innerHTML;
    button.textContent = t('copyDone');
    window.setTimeout(() => { button.innerHTML = original; }, 1800);
  }).catch(() => fallbackCopy(document.getElementById(button.dataset.copyTarget)));
}

function downloadBackup() {
  if (!keyMaterial) return;
  const backup = [t('backupTitle'), t('backupWarning'), '', 'PRIVATE_KEY_BASE64=', keyMaterial.privateBase64, '', 'PUBLIC_KEY_BASE64=', keyMaterial.publicBase64, ''].join('\n');
  const blob = new Blob([backup], { type: 'text/plain;charset=utf-8' });
  const link = document.createElement('a');
  link.href = URL.createObjectURL(blob);
  link.download = 'galaxy-watch-bakasu-signing-key-backup.txt';
  link.click();
  URL.revokeObjectURL(link.href);
}

generateButton.addEventListener('click', renderKeyPair);
regenerateButton.addEventListener('click', () => { if (window.confirm(t('regenerateConfirm'))) renderKeyPair(); });
downloadButton.addEventListener('click', downloadBackup);
document.querySelectorAll('[data-copy-target]').forEach((button) => button.addEventListener('click', () => copyText(document.getElementById(button.dataset.copyTarget).value, button)));
document.querySelectorAll('[data-lang]').forEach((button) => button.addEventListener('click', () => applyLanguage(button.dataset.lang)));

applyLanguage(currentLanguage);
