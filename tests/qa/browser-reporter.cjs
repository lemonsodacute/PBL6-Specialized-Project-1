const fs = require('node:fs');
const path = require('node:path');

class CaseReporter {
  onBegin(_config, suite) {
    this.output = process.env.QA_BROWSER_CASES;
    fs.writeFileSync(this.output, '');
    fs.writeFileSync(this.output + '.planned.json', JSON.stringify(suite.allTests().map(t => ({
      id: t.id, test: t.title, file: path.basename(t.location.file), line: t.location.line,
    }))));
  }
  onTestEnd(test, result) {
    fs.appendFileSync(this.output, JSON.stringify({
      id: test.id, test: test.title, file: path.basename(test.location.file), line: test.location.line,
      status: result.status, duration: result.duration, retry: result.retry,
      expected: test.expectedStatus, reasons: test.annotations, error: result.error?.message,
    }) + '\n');
  }
}
module.exports = CaseReporter;
