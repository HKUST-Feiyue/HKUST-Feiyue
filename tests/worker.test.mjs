import test from 'node:test';
import assert from 'node:assert/strict';
import { generateKeyPairSync, webcrypto } from 'node:crypto';
import worker, { validate, issueFor } from '../worker/src/index.js';

const { privateKey } = generateKeyPairSync('rsa', { modulusLength: 2048 });
const privatePem = privateKey.export({ type: 'pkcs8', format: 'pem' });
const signingKey = await webcrypto.subtle.importKey('pkcs8', privateKey.export({ type: 'pkcs8', format: 'der' }),
  { name: 'RSASSA-PKCS1-v1_5', hash: 'SHA-256' }, false, ['sign']);
const appEnv = { GITHUB_APP_ID: '5666636', GITHUB_APP_INSTALLATION_ID: '1234', GITHUB_APP_PRIVATE_KEY: privatePem };

const valid = {
  version: 1, category: 'career', author: '张同学 / Alex', year: '2026', term: 'fall',
  campus: 'hk', degree: 'BEng', field: '软件工程',
  destination: '某科技公司',
  body: 'My preparation / 我的准备：项目经历和面试。', contact: [], turnstileToken: 'sample-token'
};
const request = (body = valid, origin = 'https://hkust-feiyue.github.io') =>
  new Request('https://worker.example/submit', {
    method: 'POST',
    headers: { Origin: origin, 'Content-Type': 'application/json', 'CF-Connecting-IP': '203.0.113.1' },
    body: JSON.stringify(body)
  });
test('validates with the canonical schema', () => {
  assert.equal(validate(valid)?.category, 'career');
  assert.equal(validate({ ...valid, category: 'made-up' }), null);
  assert.equal(validate({ ...valid, year: '20xx' }), null);
  assert.equal(validate({ ...valid, author: '' }), null);
  assert.equal(validate({ ...valid, campus: '' }), null);
  assert.equal(validate({ ...valid, field: '' }), null);
  assert.equal(validate({ ...valid, body: 'x'.repeat(8000) })?.category, 'career');
  assert.equal(validate({ ...valid, body: 'x'.repeat(8001) }), null);
  assert.equal(validate({ ...valid, contact: 'x'.repeat(501) }), null);
  assert.equal(validate({ ...valid, author: 123 }), null);
});
test('renders a signed, reviewable Issue', async () => {
  const issue = await issueFor(validate(valid), signingKey);
  assert.match(issue.title, /^\[飞跃手册投稿\]/);
  assert.deepEqual(issue.labels, ['submission:pending']);
  assert.match(issue.body, /hkust-submission-v2:/);
  assert.match(issue.body, /^\*\*分享方向：\*\* > career/m);
  assert.match(issue.body, /\n---\n\n\*\*已分配至：\*\* @HKUST-Feiyue\/career-reviewers\n\n<!-- hkust-submission-v2:/);
  assert.doesNotMatch(issue.body, /飞跃手册经历投稿（待审核）|公开投稿，内容尚未经核实|\*\*审核组：\*\*/);
  assert.doesNotMatch(issue.body, /sample-token/);
});
test('fails closed before contacting external services', async () => {
  let contacted = false;
  const oldFetch = globalThis.fetch;
  globalThis.fetch = async () => { contacted = true; throw Error('Unexpected call'); };
  try {
    const env = { SUBMISSION_MODE: 'closed', SUBMISSIONS_DISABLED: 'true' };
    const response = await worker.fetch(request(), env);
    assert.equal(response.status, 503);
    assert.equal(contacted, false);
    assert.equal((await worker.fetch(request(valid, 'https://evil.example'), env)).status, 403);
  } finally { globalThis.fetch = oldFetch; }
});
test('rejects malformed submissions before Turnstile or GitHub', async () => {
  let contacted = false;
  const oldFetch = globalThis.fetch;
  globalThis.fetch = async () => { contacted = true; throw Error('Unexpected call'); };
  try {
    const env = {
      SUBMISSION_MODE: 'public', SUBMISSIONS_DISABLED: 'false',
      ...appEnv, TURNSTILE_SECRET: 'dummy',
      SUBMISSION_LIMITER: { limit: async () => ({ success: true }) }
    };
    const response = await worker.fetch(request({ ...valid, category: 'fake' }), env);
    assert.equal(response.status, 400);
    assert.equal(contacted, false);
  } finally { globalThis.fetch = oldFetch; }
});

test('valid verified submission creates one pending Issue', async () => {
  const calls = [];
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async (url, options) => {
    calls.push({ url: String(url), options });
    if (String(url).includes('turnstile')) return Response.json({
      success: true, hostname: 'hkust-feiyue.github.io', action: 'hkust_feiyue_submit'
    });
    if (String(url).includes('access_tokens')) return Response.json({ token: 'installation-token' });
    return Response.json({
      html_url: 'https://github.com/HKUST-Feiyue/HKUST-Feiyue/issues/57'
    }, { status: 201 });
  };
  try {
    const env = {
      SUBMISSIONS_DISABLED: 'false', SUBMISSION_MODE: 'public',
      ...appEnv, TURNSTILE_SECRET: 'test-only',
      SUBMISSION_LIMITER: { limit: async () => ({ success: true }) }
    };
    const response = await worker.fetch(request(), env);
    assert.equal(response.status, 201);
    assert.equal((await response.json()).ok, true);
    assert.equal(calls.length, 3);
    assert.deepEqual(JSON.parse(calls[1].options.body).permissions, { issues: 'write' });
    assert.equal(calls[2].options.headers.Authorization, 'Bearer installation-token');
    const body = JSON.parse(calls[2].options.body);
    assert.deepEqual(body.labels, ['submission:pending']);
    assert.match(body.body, /hkust-submission-v2:/);
    assert.doesNotMatch(body.body, /sample-token/);
  } finally { globalThis.fetch = originalFetch; }
});
test('rejects verification for another origin or action', async () => {
  const originalFetch = globalThis.fetch;
  let calls = 0;
  globalThis.fetch = async () => {
    calls++;
    return Response.json({ success: true, hostname: 'other.example', action: 'wrong_action' });
  };
  try {
    const env = {
      SUBMISSIONS_DISABLED: 'false', SUBMISSION_MODE: 'public',
      ...appEnv, TURNSTILE_SECRET: 'test-only',
      SUBMISSION_LIMITER: { limit: async () => ({ success: true }) }
    };
    const response = await worker.fetch(request(), env);
    assert.equal(response.status, 403);
    assert.equal(calls, 1);
  } finally { globalThis.fetch = originalFetch; }
});

 test('contact normalization and partial row rejection', () => {
   assert.deepEqual(validate({...valid,contact:[{type:' ',value:''},{type:' 微信 ',value:' id '}]}).contact,[{type:'微信',value:'id'}]);
   for (const contact of [[{type:'Email',value:''}],[{type:'',value:'id'}],[{type:'a',value:'x',extra:true}],[{type:'x',value:'y'}].flatMap(row=>Array(11).fill(row)),null]) {
     assert.equal(validate({...valid,contact}),null);
   }
 });
 test('rejects invalid enum values and retired metadata', () => {
   for (const change of [{campus:'other'},{degree:'Bachelor'},{year:2024},{field:''},{college:'legacy'}]) assert.equal(validate({...valid,...change}),null);
 });

test('requires an explicit Fall or Spring intake', async () => {
  for (const term of ['', undefined, 'summer', 'Fall']) assert.equal(validate({...valid,term}),null);
  for (const term of ['fall','spring']) {
    const record=validate({...valid,term});
    assert.equal(record.term,term);
    const issue=await issueFor(record,signingKey);
    assert.ok(issue.body.includes(term === 'fall' ? 'Fall' : 'Spring'));
  }
});
test('returns actionable field errors before verification', async () => {
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async () => { throw Error('Validation must run before external calls'); };
  try {
    const env = {SUBMISSIONS_DISABLED:'false',SUBMISSION_MODE:'public',...appEnv,TURNSTILE_SECRET:'test',SUBMISSION_LIMITER:{limit:async()=>({success:true})}};
    const response = await worker.fetch(request({...valid,body:'x'.repeat(8001)}),env);
    assert.equal(response.status,400);
    const result = await response.json();
    assert.deepEqual(result.validation,{field:'body',code:'length',limit:8000,count:8001});
    assert.equal(JSON.stringify(result).includes('x'.repeat(20)),false);
    const contact = await worker.fetch(request({...valid,contact:[{type:'Email',value:'x'.repeat(501)}]}),env);
    assert.deepEqual((await contact.json()).validation,{field:'contact',code:'length',limit:500,count:501,row:0,part:'value'});
  } finally { globalThis.fetch = originalFetch; }
});

test('distinguishes unknown receipt without retrying Issue creation', async () => {
  const originalFetch = globalThis.fetch, originalError = console.error;
  let calls=0;
  globalThis.fetch = async url => {
    calls++;
    if (String(url).includes('turnstile')) return Response.json({success:true,hostname:'hkust-feiyue.github.io',action:'hkust_feiyue_submit'});
    if (String(url).includes('access_tokens')) return Response.json({token:'test-token'});
    throw Error('Connection lost after sending the request');
  };
  console.error = () => {};
  try {
    const env={SUBMISSIONS_DISABLED:'false',SUBMISSION_MODE:'public',...appEnv,TURNSTILE_SECRET:'test',SUBMISSION_LIMITER:{limit:async()=>({success:true})}};
    const response=await worker.fetch(request(),env);
    assert.equal(response.status,503);
    assert.equal((await response.json()).code,'submission-unknown');
    assert.equal(calls,3);
  } finally {globalThis.fetch=originalFetch;console.error=originalError;}
});
test('reports a refused request as a service error, not an unknown receipt', async () => {
  const originalFetch=globalThis.fetch, originalError=console.error;
  let failToken=false;
  globalThis.fetch=async url=>{
    if(String(url).includes('turnstile')) return Response.json({success:true,hostname:'hkust-feiyue.github.io',action:'hkust_feiyue_submit'});
    if(String(url).includes('access_tokens')) return failToken ? Response.json({}, {status:503}) : Response.json({token:'test-token'});
    return Response.json({}, {status:422});
  };
  console.error=()=>{};
  try {
    const env={SUBMISSIONS_DISABLED:'false',SUBMISSION_MODE:'public',...appEnv,TURNSTILE_SECRET:'test',SUBMISSION_LIMITER:{limit:async()=>({success:true})}};
    for(const failure of [false,true]) {
      failToken=failure;
      const response=await worker.fetch(request(),env);
      assert.equal(response.status,503);
      assert.equal((await response.json()).code,undefined);
    }
  } finally {globalThis.fetch=originalFetch;console.error=originalError;}
});
