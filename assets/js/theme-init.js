const HKUST_LOCALES = {
  en: { name: 'English', html: 'en', og: 'en_US', turnstile: 'en' },
  zh: { name: '繁體中文', html: 'zh-Hant', og: 'zh_HK', turnstile: 'zh-TW' },
  'zh-CN': { name: '简体中文', html: 'zh-CN', og: 'zh_CN', turnstile: 'zh-CN' }
};

(() => {
  const params = new URLSearchParams(location.search);
  document.documentElement.dataset.view = params.has('category') || params.get('view') === 'all' || ['campus','year','degree'].some(key => params.has(key)) ? 'archive' : 'home';
  let language = params.get('lang');
  try {
    if (!Object.hasOwn(HKUST_LOCALES, language)) language = localStorage.getItem('hkust-feiyue-lang');
    const saved = localStorage.getItem('hkust-theme');
    if (saved === 'light' || saved === 'dark') document.documentElement.dataset.theme = saved;
  } catch {}
  const locale = Object.hasOwn(HKUST_LOCALES, language) ? HKUST_LOCALES[language] : HKUST_LOCALES.en;
  document.documentElement.lang = locale.html;
  if (locale !== HKUST_LOCALES.en) document.documentElement.dataset.languagePending = '';
})();
