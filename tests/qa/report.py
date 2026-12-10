"""Render the Vietnamese QA report using only collected runner evidence."""
from collections import Counter
from math import ceil
from datetime import datetime, timezone, timedelta


def table(columns, rows):
    def line(cells):
        return '| ' + ' | '.join(str(x).replace('|', r'\|') for x in cells) + ' |'
    return '\n'.join([line(columns),line(['---']*len(columns)),*(line(row) for row in rows)])


def render(data, cases, scope, folder):
    counts=data['counts']
    labels={'Unit':'Unit và controller cô lập','Playwright':'Giao diện Playwright','Newman':'API Newman',
            'JMeter':'Kịch bản JMeter','Security':'Kiểm soát bảo mật','Backend regression':'Toàn bộ backend, gồm cả unit'}
    result=[]
    for suite,label in labels.items():
        c=counts[suite]
        p,f=c.get('passed',0),c.get('failed',0)
        result.append([label,sum(c.values()),p,f,c.get('skipped',0),c.get('blocked',0),c.get('pending',0),
                       f'{p/(p+f):.2%}' if p+f else '—'])
    rows=table(['Nhóm','Tổng','Passed','Failed','Skipped','Blocked','Chờ','Tỷ lệ đạt'],result)
    cov=data['coverage']
    coverage=[]
    for group in ['app/services','app/api','app/schemas','app/proctoring','app (all)']:
        values=[]
        for suite in ('Unit','Backend regression'):
            v=cov[suite][group]
            values.append(f"{v['covered']}/{v['statements']} ({v['percent']:.2f}%)")
        coverage.append([group,*values])
    perf=[]
    for scenario,r in data['performance'].items():
        perf.append([scenario,r['max_threads'],r['samples'],r['avg_ms'],r['p95_ms'],r['rps'],r['errors'],r['error_pct']])
    alerts={}
    for alert in data['zap']['alerts']:
        alerts.setdefault((alert['risk'],alert['name']),set()).add(alert['url'].split('?')[0])
    alert_table=table(['ZAP','Phát hiện','Số URL riêng biệt'],[(risk,name,len(urls)) for (risk,name),urls in sorted(alerts.items())])
    http=data['http']
    ui=[r for r in cases if r[0]=='Playwright']
    ui_fail=Counter(r[1] for r in ui if r[3]=='failed')
    ui_table=table(['Spec có nhiều ca lỗi nhất','Số ca lỗi'],ui_fail.most_common(12))
    blockers=Counter((r[0],r[4]) for r in cases if r[3] in ('blocked','skipped'))
    blocker_table=table(['Nhóm','Điều kiện chưa đáp ứng hoặc lý do bỏ qua','Số ca'],
                        [(suite,reason,n) for (suite,reason),n in sorted(blockers.items())])
    real=[r for r in ui if r[1] in ('qa-bank-roundtrip.spec.ts','qa-account-roundtrip.spec.ts','release-live.spec.ts','academic-demo-real.spec.ts')
          or r[1]=='support-chat.spec.ts' and 'real' in r[2].lower()]
    role_table=table(['Luồng nghiệp vụ có dữ liệu thực','Trạng thái'],[(r[2],r[3]) for r in real])
    unit_services=cov['Unit']['app/services']
    deficit=max(0,ceil(.8*unit_services['statements'])-unit_services['covered'])
    gaps=table(['Service có nhiều dòng chưa phủ bằng unit','Dòng chưa phủ','Tổng dòng lệnh'],
               [(item['file'],item['missing'],item['statements']) for item in data['unit_service_gaps'][:6]])
    report=f"""# Kết quả kiểm thử AI PROCTO

Báo cáo cập nhật lúc {datetime.now(timezone(timedelta(hours=7))).strftime('%d/%m/%Y %H:%M')} giờ Việt Nam. Bằng chứng gồm các đợt kiểm thử trên cùng snapshot ứng dụng.

Kết quả lấy từ snapshot của working tree trên Windows, PostgreSQL QA và bản build production của Next.js. Backend thực tế dùng Python, FastAPI và SQLAlchemy. Bộ unit dùng unittest, unittest.mock và coverage.py tương ứng với runtime này. Báo cáo tách riêng coverage unit và coverage khi chạy thêm các ca tích hợp.

## Kết quả thực thi

{rows}

Tỷ lệ đạt là Passed/(Passed + Failed). Một ca Newman tương ứng một request có ít nhất một assertion, một ca hiệu năng tương ứng một kịch bản. Dòng toàn bộ backend bao gồm các ca unit nên không cộng hai dòng này. “Chờ” là ID Playwright trong kế hoạch chưa có kết quả. “Blocked” gồm các ca runner bỏ qua có điều kiện vì cần fixture riêng, nhà cung cấp hoặc worker chưa sẵn sàng. “Skipped” giữ các điều kiện chạy khác do tác giả test đặt.

## Chức năng và nguồn kiểm tra

Kho có {scope['snapshot_file_count']} tệp trong danh mục snapshot, {len(scope['documents'])} tài liệu Markdown, {len(scope['configurations'])} tệp cấu hình trong danh mục và {len(scope['pages'])} trang Next.js. Backend phân tách router, schema, service, model, migration và worker xử lý ảnh. Báo cáo cấu trúc liệt kê đường dẫn, định nghĩa Python, trang, mục lục nghiệp vụ và cấu hình. OpenAPI trong repository mô tả {scope['http']['versioned_contract_operations']} thao tác. Ứng dụng thực tế công bố {scope['http']['documented_operations']} thao tác trên {scope['http']['paths']} đường dẫn và có thêm ba alias. [Danh mục source và hợp đồng](results/scope.json)

| Vai trò | Nghiệp vụ đã đưa vào phạm vi |
| --- | --- |
| Sinh viên | Đăng nhập và khôi phục tài khoản, hồ sơ và thẻ sinh viên, lớp và lịch, vào thi, lưu và nộp đáp án, xem điểm và luyện tập, thông báo và hỗ trợ |
| Giảng viên | Lớp và ghi danh, câu hỏi và tài liệu, tạo và giao đề, chấm tự luận, báo cáo, giám sát, phòng học trực tuyến và công bố bản ghi |
| Quản trị | Quản lý người dùng và trạng thái tài khoản, cấu hình, nhật ký, thẻ sinh viên, hỗ trợ và chẩn đoán truy xuất tri thức |

## Unit và hồi quy backend

{table(['Phạm vi','Unit','Toàn bộ backend'],coverage)}

Đơn vị là dòng lệnh thực thi trong coverage.py. Mẫu số gồm cả file trong app chưa được thực thi. So mốc 80% với hàng app/services cột Unit. Cột toàn bộ backend bao gồm giao dịch, TestClient, kiểm thử migration và PostgreSQL. Các worker ở interpreter khác có kết quả ca riêng. Số dòng ở interpreter worker không được cộng vào coverage của app.

Các ca mới kiểm tra cách chấm lựa chọn cũ và nhiều đáp án, validator mật khẩu/token, thời điểm sát hạn nộp, xử lý ngoại lệ và tra cứu học vụ tiếng Việt. Fixture của một số ca cũ được bổ sung bảng phụ thuộc mà schema hiện tại yêu cầu.

Cần thực thi thêm {deficit} dòng nghiệp vụ khác nhau bằng unit test để đạt 80% trên snapshot này. Các service chứa nhiều truy vấn và giao dịch được kiểm tra chủ yếu qua bộ tích hợp. Nhóm bản ghi có thêm ca kiểm tra giao thức Egress, xử lý timeout và ranh giới thời gian xóa file.

{gaps}

## Kiểm thử giao diện

Playwright chạy Chrome với một worker. Các spec có fixture HTTP bao phủ giao diện, bố cục, validation và trạng thái lỗi. Các spec dùng tài khoản QA thật kiểm tra xuyên giao diện, FastAPI và PostgreSQL. Cùng một ID chỉ được đếm một lần theo kết quả mới nhất đã ghi nhận cho snapshot.

{role_table}

{ui_table}

Một số assertion đang đối chiếu giá trị màu, độ dày đường viền, class CSS và chuỗi giao diện cũ. So sánh Expected/Received và ảnh trong thư mục attachments với đặc tả trước khi sửa UI hoặc expectation. Mỗi dòng lỗi có tên ca, mô tả quan sát và lệnh chạy lại. [Các ca lỗi](results/failures.csv)

## API

Newman đã gọi {http['newman_exercised']}/{http['total']} thao tác theo cặp method và route. {http['newman_2xx']} thao tác trả ít nhất một phản hồi 2xx qua Newman, {http['either_2xx']} thao tác trả 2xx qua Newman hoặc FastAPI TestClient. Các endpoint bị thu hồi trả 410, điểm nhận sự kiện cũ trả 403. Một phản hồi 401 đúng hợp đồng xác nhận chốt xác thực, chưa chứng minh nhánh nghiệp vụ có dữ liệu. [Ma trận mã HTTP theo thao tác](results/http-operations.csv)

Luồng có dữ liệu gồm tạo và khôi phục tài khoản QA, CRUD ngân hàng, ghi danh và thu hồi quyền, giao đề có trắc nghiệm và tự luận, nộp bài, chấm và đọc lại điểm ở hai vai trò, luyện tập câu chưa trả lời, tải video và đọc bản ghi sau công bố. Video là một khung màu tự sinh. Ca bản ghi dùng metadata và MP4 fixture ở giai đoạn READY, kiểm tra công bố, tải và thu hồi qua API thật. Dịch vụ Egress ghi hình từ một phòng thật là điều kiện riêng.

## Hiệu năng local

{table(['Kịch bản','Luồng đỉnh','Request','TB ms','P95 ms','Request/s','Request lỗi','Lỗi %'],perf)}

Mỗi tài khoản sinh viên đọc danh sách lớp, số thông báo chưa đọc và hồ sơ. Mỗi kịch bản khởi động API mới. Mốc đạt yêu cầu là đủ luồng đỉnh và không có sample lỗi. Ở 100 người dùng, log API ghi SQLAlchemy QueuePool chạm 5 kết nối cộng 10 overflow, thời gian chờ pool 30 giây. JMeter dừng chờ phản hồi sau 15 giây. Đây là một điểm nghẽn đã quan sát trong cấu hình local. Để xác định nguyên nhân sâu hơn, đo thời gian giữ và trả kết nối từng endpoint, kiểm tra truy vấn chậm và số worker rồi chạy lại cùng JMX. Dữ liệu từng endpoint và tên file JTL nằm trong [số đo chi tiết](results/measurements.json).

## Bảo mật

ZAP Safe phân tích thụ động traffic local, gồm đăng nhập, xác minh vai trò, đọc hồ sơ, logout, refresh, CORS preflight và HTML của trang đăng nhập. Hai assertion thất bại trên header HTML của /login.

{alert_table}

| Phạm vi | Bằng chứng và giới hạn |
| --- | --- |
| SQL injection | Kiểm tra tĩnh các call site tạo SQL và cách truyền tham số. Phép rà soát mẫu có giới hạn với luồng dữ liệu qua helper. |
| XSS | Rà các vị trí React chèn HTML trực tiếp và kiểm tra dữ liệu chứa dấu nháy, wildcard, thẻ định dạng vô hại trong spec qa-bank-roundtrip. Kết quả riêng của spec được ghi ở trên. |
| CSRF | Kiểm tra SameSite, HttpOnly và preflight giữa origin được phép và origin ngoài allowlist. Phạm vi này chưa chứng minh mọi thao tác đổi trạng thái đều có bảo vệ CSRF. |
| Phân quyền | Chạy kiểm tra vai trò ở API/settings, quyền lớp, cuộc hội thoại và truy cập bản ghi trước/sau công bố. |
| Xác thực và phiên | Cả ba vai trò đăng nhập được và nhận đúng danh tính. Kiểm tra auth/me và refresh từ client đã logout. Việc thu hồi mọi token phía máy chủ chưa được xác minh đầy đủ. |

## Vấn đề và cách tái hiện

| Vấn đề | Mức độ | Tái hiện và đề xuất |
| --- | --- | --- |
| Pool kết nối bão hòa ở 100 sinh viên | Cao trong cấu hình đã đo | Chạy kịch bản load, stress và spike bằng lệnh JMeter trong README. Đối chiếu P95, lỗi timeout và log API của cùng thư mục trial. Đo thời gian sử dụng kết nối trước khi thay đổi giới hạn. |
| Trang đăng nhập thiếu CSP và chính sách chống nhúng | Trung bình theo ZAP | Mở /login trên frontend QA, kiểm tra response headers hoặc chạy lại passive.py. Thiết lập CSP phù hợp với script bootstrap và frame-ancestors theo chính sách triển khai, sau đó kiểm tra lại đăng nhập. |
| Thiếu nosniff ở một số phản hồi và lộ X-Powered-By | Thấp theo ZAP | Đối chiếu method và URL của từng cảnh báo trong measurements.json. Bổ sung nosniff nơi thích hợp và cấu hình Next.js ẩn header nhận dạng. |
| Fallback Gemini khi ảnh bị từ chối | Trung bình | Chạy ca test_gemini_provider trong failures.csv. Test ghi nhận lần gọi tiếp theo vẫn có nội dung multimodal dù hợp đồng kiểm thử yêu cầu văn bản. Đối chiếu chính sách thử lại và cảnh báo gắn với nguồn ảnh. |
| Bất đồng mã lỗi trong đường vào thi sau migration | Trung bình | Chạy ca test_identity_migrations trên DB QA. Assertion mong IDENTITY_VERIFICATION_REQUIRED, API trả FINAL_IDENTITY_VERIFICATION_REQUIRED. Đồng bộ đặc tả, bộ xử lý lỗi frontend và test sau khi xác nhận giao thức. |
| Template CORS và assertion khác nhau | Thấp, cấu hình phát triển | Chạy ca test_release_configuration. Template cho phép hai địa chỉ loopback, assertion cũ chỉ nhận localhost. Xác nhận danh sách mong muốn và cập nhật hợp đồng tương ứng. |

Các mức độ trên tách lỗi tái hiện khỏi tác động giả định. Mỗi assertion thất bại khác, kể cả lỗi UI phụ thuộc kích thước màn hình, có bản ghi riêng trong [failures.csv](results/failures.csv). Lệnh chạy lại dựa trên module, tên ca unittest hoặc vị trí spec Playwright.

## Tệp và cách chạy lại

{blocker_table}

Mã kiểm thử mới ở backend/tests gồm test_grading_options.py, test_validation_contract.py, test_academic_lookup_boundaries.py, test_attempt_deadline.py và test_recording_boundaries.py. Bốn fixture được cập nhật trong test_calendar_window.py, test_collections.py, test_exam_deletion_request.py và test_student_card_previews.py. Trong tests/e2e, qa-bank-roundtrip.spec.ts và qa-account-roundtrip.spec.ts là các ca mới, release-live.spec.ts dùng địa chỉ API QA.

Danh mục dưới đây liệt kê các tệp bên trong tests/qa.

"""
    files=sorted(f.relative_to(folder).as_posix() for f in folder.rglob('*')
                 if f.is_file() and '__pycache__' not in f.parts and f.name!='REPORT.md')
    report+='\n'.join('- `'+f+'`' for f in ['REPORT.md',*files])
    report+='\n\nDữ liệu thô ở artifacts/system-qa, bao gồm JUnit XML, kết quả Playwright theo ID, coverage JSON, log API, JTL và cảnh báo ZAP. Thư mục này chứa cả dữ liệu xác thực QA dùng riêng. Các lệnh PowerShell để tạo môi trường và chạy lại từng nhóm nằm trong [README](README.md).\n'
    (folder/'REPORT.md').write_text(report,encoding='utf-8')
