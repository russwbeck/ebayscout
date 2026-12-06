/**
 * gmail_monthly_export.gs
 *
 * Google Apps Script that replaces manual monthly Gmail Takeout exports.
 * Runs on the 1st of each month inside the operator's Gmail account (no OAuth
 * refresh-token expiry), searches for the previous month's eBay sale,
 * shipping-label and order-confirmation emails, and POSTs them to ebay-scout's
 * Cloud Run `/email-ingest` endpoint.
 *
 * Script Properties required (Project Settings -> Script Properties):
 *   EBAYSCOUT_URL           e.g. https://ebay-scout-404960106109.us-east1.run.app
 *   PIPELINE_SHARED_SECRET  same secret mounted on ebay-scout in Secret Manager
 *
 * See GMAIL_MONTHLY_EXPORT.md for step-by-step setup.
 */

var EBAY_SUBJECT_FILTER =
  '(subject:"Order confirmed" OR ' +
  'subject:"Your order is confirmed" OR ' +
  'subject:"Your order is in" OR ' +
  'subject:"Refund issued for order" OR ' +
  'subject:"You made the sale" OR ' +
  'subject:"Your item sold" OR ' +
  'subject:"shipping label is ready" OR ' +
  'subject:"buyer opened" OR ' +
  'subject:"received your refund")';

/**
 * Scheduled monthly entry point (runs on the 1st of the month).
 * Pulls the previous calendar month in America/New_York.
 */
function runMonthlyExport() {
  var prev = previousMonthParts_();
  return runForMonth(prev.year, prev.month, false);
}

/**
 * Safe one-click test from the Apps Script toolbar: parses the previous month
 * and prints the summary without writing to BigQuery, price_log, or Slack.
 */
function testPreviousMonthDryRun() {
  var prev = previousMonthParts_();
  return runForMonth(prev.year, prev.month, true);
}

/**
 * Pull a specific calendar month (month is 1..12) and POST to /email-ingest.
 * Example backfill: runForMonth(2026, 11, false)
 */
function runForMonth(year, month, dryRun) {
  var props = PropertiesService.getScriptProperties();
  var baseUrl = (props.getProperty('EBAYSCOUT_URL') || '').replace(/\/+$/, '');
  var secret = props.getProperty('PIPELINE_SHARED_SECRET') || '';
  if (!baseUrl || !secret) {
    throw new Error(
      'Set EBAYSCOUT_URL and PIPELINE_SHARED_SECRET in Project Settings -> Script Properties.'
    );
  }

  var start = formatGmailDate_(year, month, 1);
  var nextYear = month === 12 ? year + 1 : year;
  var nextMonth = month === 12 ? 1 : month + 1;
  var end = formatGmailDate_(nextYear, nextMonth, 1);
  var monthTag = year + '-' + pad2_(month);

  var query = 'from:ebay.com after:' + start + ' before:' + end + ' ' + EBAY_SUBJECT_FILTER;
  Logger.log('Searching Gmail: %s', query);

  var messages = fetchMessages_(query);
  Logger.log('Matched %s message(s) for %s', messages.length, monthTag);

  var payload = {
    month: monthTag,
    dry_run: Boolean(dryRun),
    messages: messages,
  };

  var resp = UrlFetchApp.fetch(baseUrl + '/email-ingest', {
    method: 'post',
    contentType: 'application/json',
    headers: { 'X-Pipeline-Secret': secret },
    payload: JSON.stringify(payload),
    muteHttpExceptions: true,
  });

  var code = resp.getResponseCode();
  var text = resp.getContentText();
  Logger.log('HTTP %s: %s', code, text);
  if (code < 200 || code >= 300) {
    throw new Error('ebay-scout /email-ingest returned HTTP ' + code + ': ' + text.slice(0, 400));
  }
  return JSON.parse(text);
}

/**
 * One-click installer: creates a monthly trigger on the 1st at 8:00 AM ET.
 * Replaces any existing trigger for runMonthlyExport so it never duplicates.
 */
function installMonthlyTrigger() {
  var triggers = ScriptApp.getProjectTriggers();
  for (var i = 0; i < triggers.length; i++) {
    if (triggers[i].getHandlerFunction() === 'runMonthlyExport') {
      ScriptApp.deleteTrigger(triggers[i]);
    }
  }
  ScriptApp.newTrigger('runMonthlyExport')
    .timeBased()
    .onMonthDay(1)
    .atHour(8)
    .create();
  Logger.log('Installed monthly trigger for runMonthlyExport (1st of month, 8 AM).');
}

// --- helpers -----------------------------------------------------------------

function fetchMessages_(query) {
  var out = [];
  var seen = {};
  var start = 0;
  var pageSize = 100;
  while (true) {
    var threads = GmailApp.search(query, start, pageSize);
    if (!threads.length) break;
    for (var i = 0; i < threads.length; i++) {
      var msgs = threads[i].getMessages();
      for (var j = 0; j < msgs.length; j++) {
        var m = msgs[j];
        var msgId = '';
        try {
          msgId = m.getHeader('Message-ID') || '';
        } catch (e) {
          msgId = '';
        }
        if (!msgId) msgId = m.getId();
        if (seen[msgId]) continue;
        seen[msgId] = true;
        out.push({
          message_id: msgId,
          date: m.getDate().toISOString(),
          subject: m.getSubject() || '',
          html: m.getBody() || '',
        });
      }
    }
    if (threads.length < pageSize) break;
    start += pageSize;
  }
  return out;
}

function previousMonthParts_() {
  var now = new Date();
  var tz = 'America/New_York';
  var y = Number(Utilities.formatDate(now, tz, 'yyyy'));
  var m = Number(Utilities.formatDate(now, tz, 'M'));
  if (m === 1) {
    return { year: y - 1, month: 12 };
  }
  return { year: y, month: m - 1 };
}

function pad2_(n) {
  return n < 10 ? '0' + n : String(n);
}

function formatGmailDate_(y, m, d) {
  return y + '/' + pad2_(m) + '/' + pad2_(d);
}
