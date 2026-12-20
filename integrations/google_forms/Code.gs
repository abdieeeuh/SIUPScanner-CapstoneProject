/** Owner-installed Google Forms bridge. Do not deploy until owner authorizes it.
 * Script Properties: FORM_ID (editor ID, not public ID), SHARED_SECRET >=32 chars,
 * EXPECTED_PUBLISHED_FORM_ID, LEDGER_SPREADSHEET_ID, AUTO_SUBMIT_ENABLED=false.
 * Never log request bodies, signatures, secrets, or response contents.
 */
const AV_FIELDS = ['Petugas', 'JENIS ARSIP / URAIAN INFORMASI', 'ALAMAT', 'TAHUN',
  'TINGKAT PERKEMBANGAN', 'JUMLAH', 'NOMOR BOKS', 'NOMOR BERKAS'];
const AV_SHEET = 'arsip_vision_ledger';

function hex_(bytes) {
  return bytes.map(value => ('0' + ((value + 256) % 256).toString(16)).slice(-2)).join('');
}
function sign_(text, secret) {
  return hex_(Utilities.computeHmacSha256Signature(text, secret, Utilities.Charset.UTF_8));
}
function equal_(left, right) {
  if (typeof left !== 'string' || typeof right !== 'string' || left.length !== right.length) return false;
  let difference = 0;
  for (let i = 0; i < left.length; i++) difference |= left.charCodeAt(i) ^ right.charCodeAt(i);
  return difference === 0;
}
function canonical_(payload) {
  const sorted = {};
  Object.keys(payload).sort().forEach(key => { sorted[key] = payload[key]; });
  return JSON.stringify(sorted);
}
function hash_(payload) {
  return hex_(Utilities.computeDigest(Utilities.DigestAlgorithm.SHA_256, canonical_(payload), Utilities.Charset.UTF_8));
}
function title_(value) { return String(value).replace(/\s+/g, ' ').trim(); }
function output_(request, status, remoteId, secret) {
  const body = JSON.stringify({version: 1, status: status,
    idempotency_key: request.idempotency_key || '', payload_hash: request.payload_hash || '',
    request_nonce: request.nonce || '', remote_response_id: remoteId || null});
  return ContentService.createTextOutput(JSON.stringify({body: body, signature: sign_(body, secret)}))
    .setMimeType(ContentService.MimeType.JSON);
}
function form_(properties) {
  const formId = properties.getProperty('FORM_ID');
  const expected = properties.getProperty('EXPECTED_PUBLISHED_FORM_ID');
  if (!formId || !expected) throw new Error('CONFIGURATION');
  const form = FormApp.openById(formId);
  if (form.getPublishedUrl().indexOf('/d/e/' + expected + '/') < 0) throw new Error('WRONG_FORM');
  return form;
}
function sheet_(properties) {
  const id = properties.getProperty('LEDGER_SPREADSHEET_ID');
  if (!id) throw new Error('CONFIGURATION');
  const sheet = SpreadsheetApp.openById(id).getSheetByName(AV_SHEET);
  if (!sheet || sheet.getRange(1, 1).getValue() !== 'idempotency_key') throw new Error('LEDGER_NOT_READY');
  return sheet;
}
function entry_(sheet, key) {
  if (sheet.getLastRow() < 2) return null;
  const found = sheet.getRange(2, 1, sheet.getLastRow() - 1, 1).createTextFinder(key)
    .matchEntireCell(true).matchCase(true).findNext();
  return found ? {row: found.getRow(), values: sheet.getRange(found.getRow(), 1, 1, 6).getValues()[0]} : null;
}
function question_(item) {
  const type = String(item.getType());
  if (type === 'TEXT') return item.asTextItem();
  if (type === 'PARAGRAPH_TEXT') return item.asParagraphTextItem();
  if (type === 'LIST') return item.asListItem();
  if (type === 'MULTIPLE_CHOICE') return item.asMultipleChoiceItem();
  if (['SECTION_HEADER', 'PAGE_BREAK', 'IMAGE', 'VIDEO'].indexOf(type) >= 0) return null;
  throw new Error('UNSUPPORTED_QUESTION');
}
function response_(form, payload) {
  if (!payload || Array.isArray(payload) || Object.keys(payload).length !== AV_FIELDS.length ||
      AV_FIELDS.some(key => typeof payload[key] !== 'string' || !payload[key].trim())) throw new Error('INVALID_FIELDS');
  if (payload['JENIS ARSIP / URAIAN INFORMASI'].length > 2000 || payload.ALAMAT.length > 10000 ||
      !/^[0-9]{4}$/.test(payload.TAHUN) || !/^[0-9]+$/.test(payload['NOMOR BOKS']) ||
      !/^[1-9][0-9]*$/.test(payload['NOMOR BERKAS']) || payload.JUMLAH !== '1' ||
      ['BAIK', 'RUSAK', 'SOBEK'].indexOf(payload['TINGKAT PERKEMBANGAN']) < 0) throw new Error('INVALID_FIELDS');
  if (!form.isAcceptingResponses()) throw new Error('FORM_CLOSED');
  const items = {};
  form.getItems().forEach(item => {
    const question = question_(item);
    if (!question) return;
    const title = title_(item.getTitle());
    if (AV_FIELDS.indexOf(title) < 0 || items[title]) throw new Error('FORM_MAPPING_CHANGED');
    items[title] = question;
  });
  if (Object.keys(items).length !== AV_FIELDS.length) throw new Error('FORM_MAPPING_CHANGED');
  let response = form.createResponse();
  AV_FIELDS.forEach(label => {
    const item = items[label];
    if (typeof item.getChoices === 'function' && !item.getChoices().some(choice => choice.getValue() === payload[label])) {
      throw new Error('INVALID_CHOICE');
    }
    response = response.withItemResponse(item.createResponse(payload[label]));
  });
  return response;
}

function doPost(event) {
  const properties = PropertiesService.getScriptProperties();
  const secret = properties.getProperty('SHARED_SECRET') || '';
  // Unsigned configuration/auth failures cannot be mistaken for a remote receipt.
  if (secret.length < 32) return ContentService.createTextOutput('{"error":"NOT_CONFIGURED"}');
  let request = {};
  try {
    if (!event.postData || event.postData.contents.length > 200000) throw new Error('INVALID_REQUEST');
    const envelope = JSON.parse(event.postData.contents);
    if (typeof envelope.body !== 'string' || envelope.body.length > 100000 ||
        !equal_(envelope.signature, sign_(envelope.body, secret))) throw new Error('INVALID_SIGNATURE');
    request = JSON.parse(envelope.body);
    if (request.version !== 1 || ['submit', 'status'].indexOf(request.action) < 0 ||
        !/^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$/.test(request.idempotency_key) ||
        !/^[0-9a-f]{64}$/.test(request.payload_hash) || !/^[0-9a-f]{32}$/.test(request.nonce) ||
        !Number.isInteger(request.issued_at) || Math.abs(Date.now() / 1000 - request.issued_at) > 300) {
      throw new Error('INVALID_REQUEST');
    }
  } catch (_) { return output_(request, 'REJECTED', null, secret); }
  const lock = LockService.getScriptLock();
  if (!lock.tryLock(10000)) return output_(request, 'UNAVAILABLE', null, secret);
  let submitting = false;
  try {
    const sheet = sheet_(properties);
    const prior = entry_(sheet, request.idempotency_key);
    if (prior) {
      if (prior.values[1] !== request.payload_hash) return output_(request, 'REJECTED', null, secret);
      if (prior.values[2] === 'SUBMITTED' && prior.values[3]) return output_(request, 'SUBMITTED', String(prior.values[3]), secret);
      // A previous execution may have stopped after submit but before saving ID.
      // Never resubmit SENDING/UNCERTAIN, even with the same UUID.
      return output_(request, 'UNCERTAIN', null, secret);
    }
    if (request.action === 'status') return output_(request, 'NOT_FOUND', null, secret);
    if (properties.getProperty('AUTO_SUBMIT_ENABLED') !== 'true' || hash_(request.payload) !== request.payload_hash) {
      return output_(request, 'REJECTED', null, secret);
    }
    const response = response_(form_(properties), request.payload); // Validate before claim/send.
    const now = new Date().toISOString();
    submitting = true; // Any failure after claiming is conservatively uncertain.
    sheet.appendRow([request.idempotency_key, request.payload_hash, 'SENDING', '', now, now]);
    SpreadsheetApp.flush(); // Persist a claim before crossing the submission boundary.
    const row = entry_(sheet, request.idempotency_key).row;
    submitting = true;
    const submitted = response.submit();
    const responseId = submitted.getId();
    if (!responseId) return output_(request, 'UNCERTAIN', null, secret);
    sheet.getRange(row, 3, 1, 4).setValues([['SUBMITTED', String(responseId), now, new Date().toISOString()]]);
    SpreadsheetApp.flush();
    return output_(request, 'SUBMITTED', String(responseId), secret);
  } catch (_) {
    return output_(request, submitting ? 'UNCERTAIN' : 'REJECTED', null, secret);
  } finally { lock.releaseLock(); }
}

/** Owner-run setup. Creates a private ledger only if no spreadsheet ID exists.
 * No form response is created; form settings and questions are never modified.
 */
function initializeAuthorizedLedger() {
  const properties = PropertiesService.getScriptProperties();
  if ((properties.getProperty('SHARED_SECRET') || '').length < 32) throw new Error('Configure secret first');
  form_(properties);
  let id = properties.getProperty('LEDGER_SPREADSHEET_ID');
  if (!id) {
    id = SpreadsheetApp.create('Arsip Vision private submission ledger').getId();
    properties.setProperty('LEDGER_SPREADSHEET_ID', id);
  }
  const spreadsheet = SpreadsheetApp.openById(id);
  let sheet = spreadsheet.getSheetByName(AV_SHEET);
  if (!sheet) sheet = spreadsheet.insertSheet(AV_SHEET);
  if (sheet.getLastRow() === 0) {
    sheet.appendRow(['idempotency_key', 'payload_hash', 'state', 'response_id', 'created_at', 'updated_at']);
    sheet.setFrozenRows(1);
  }
  if (!properties.getProperty('AUTO_SUBMIT_ENABLED')) properties.setProperty('AUTO_SUBMIT_ENABLED', 'false');
  SpreadsheetApp.flush();
}

/** Owner-only manual reconciliation. This is not exposed through doPost.
 * Retrieve a real existing response ID in the owner's Forms context, then invoke
 * this function from an owner-authored wrapper. All eight values must hash-match.
 * No 'not sent' reset endpoint exists: never erase an uncertain ledger entry.
 */
function reconcileExistingResponse(idempotencyKey, responseId) {
  const lock = LockService.getScriptLock();
  lock.waitLock(10000);
  try {
    const properties = PropertiesService.getScriptProperties();
    const sheet = sheet_(properties);
    const prior = entry_(sheet, idempotencyKey);
    if (!prior) throw new Error('No ledger entry');
    if (prior.values[2] === 'SUBMITTED' && prior.values[3] !== responseId) throw new Error('Already associated');
    const response = form_(properties).getResponse(responseId);
    const payload = {};
    response.getItemResponses().forEach(itemResponse => {
      const label = title_(itemResponse.getItem().getTitle());
      if (AV_FIELDS.indexOf(label) >= 0) payload[label] = String(itemResponse.getResponse());
    });
    if (hash_(payload) !== prior.values[1] || response.getId() !== responseId) throw new Error('Response does not match original payload');
    sheet.getRange(prior.row, 3, 1, 4).setValues([['SUBMITTED', responseId, prior.values[4], new Date().toISOString()]]);
    SpreadsheetApp.flush();
  } finally { lock.releaseLock(); }
}
