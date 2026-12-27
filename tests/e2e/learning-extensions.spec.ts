import { expect, test, type Page } from '@playwright/test';
import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { uiSession } from './ui-fixtures';

// New routes can require a cold compilation on the shared development server.
test.setTimeout(120_000);

const question = { question_id:'question-1', attempt_id:'attempt-1', exam_title:'Kiểm tra mạng máy tính', content:'Mã HTTP nào biểu thị không tìm thấy tài nguyên?', type:'mcq_single', topic:'HTTP', options_json:[{id:'a',text:'404'},{id:'b',text:'200'}], student_answer:{selected_option_id:'b'}, correct_answer:{correct_option_id:'a'}, explanation:'Mã 404 biểu thị tài nguyên không tồn tại.', note:'', mastered:false };
const review = { id:'review-1', kind:'GRADE', attempt_id:'attempt-1', question_id:'question-1', event_id:null, reason:'Em đề nghị giảng viên kiểm tra lại đáp án đã lưu.', status:'PENDING', response:null, previous_points:null, revised_points:null, current_points:'0', max_points:'1', reviewed_at:null, created_at:'2026-11-29T01:00:00Z', exam_id:'exam-1', exam_title:'Kiểm tra mạng máy tính', student_name:'Nguyễn Minh Anh', student_code:'SV001', reviewer_name:null, target_label:question.content, event_version:null, event_status:null };
const summaryContent = { overview:'Buổi học giới thiệu giao thức HTTP và ý nghĩa các mã phản hồi.', chapters:[{seconds:0,title:'Giao thức HTTP',summary:'HTTP trao đổi dữ liệu giữa máy khách và máy chủ.',source_excerpt:'HTTP là giao thức trao đổi dữ liệu.'}], questions:[{question:'Mã 404 có ý nghĩa gì?',answer:'Không tìm thấy tài nguyên.',source_excerpt:'Mã 404 cho biết không tìm thấy tài nguyên.'}] };

async function fixture(page: Page, role='student') {
  await uiSession(page, role);
  await page.context().addCookies([{name:'auth_token',value:`fixture.${Buffer.from(JSON.stringify({role})).toString('base64url')}.fixture`,url:process.env.PLAYWRIGHT_BASE_URL || 'http://localhost:3000'}]);
}

async function routes(page: Page, pattern: string, handler: (pathname: string, method: string, body: any) => unknown) {
  await page.route(pattern, async route => {
    const method = route.request().method();
    const headers = { 'access-control-allow-origin': route.request().headers().origin || 'http://localhost:3000', 'access-control-allow-credentials':'true', 'access-control-allow-headers':'authorization,content-type', 'access-control-allow-methods':'GET,POST,PUT,OPTIONS' };
    if (method === 'OPTIONS') return route.fulfill({status:204,headers});
    return route.fulfill({headers,json:handler(new URL(route.request().url()).pathname,method,method === 'GET' ? null : route.request().postDataJSON())});
  });
}

test('student saves notes and completes a separate practice session on mobile', async ({ page }, info) => {
  await page.setViewportSize({width:390,height:844}); await fixture(page);
  let savedNote: any, submission: any;
  await routes(page,'**/api/v1/learning/**',(url,method,body) => {
    if (url.endsWith('/notebook/question-1')) { savedNote = body; return {data:body}; }
    if (url.endsWith('/notebook')) return {data:[question],meta:{total:1,page:1,limit:20,topics:['HTTP']}};
    if (url.endsWith('/practice') && method === 'GET') return {data:[]};
    if (url.endsWith('/practice') && method === 'POST') return {data:{id:'practice-1',created_at:'2026-11-29',submitted_at:null,correct_count:null,total:1,questions:[question],responses:null}};
    if (url.endsWith('/submit')) { submission = body; return {data:{id:'practice-1',created_at:'2026-11-29',submitted_at:'2026-11-29',correct_count:1,total:1,questions:[question],responses:[{question_id:'question-1',selected:['a'],is_correct:true}]}}; }
    return {data:[]};
  });
  await page.goto('/student/notebook');
  await expect(page.getByRole('heading',{name:'Sổ tay câu sai',exact:true})).toBeVisible({timeout:45_000});
  await page.getByLabel('Ghi chú của bạn').fill('Phân biệt 404 và 200.');
  await page.getByRole('button',{name:'Lưu ghi chú',exact:true}).click();
  await expect(page.getByRole('status').filter({hasText:'Đã lưu ghi chú'})).toBeVisible();
  expect(savedNote.note).toBe('Phân biệt 404 và 200.');
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
  await page.screenshot({path:info.outputPath('notebook-mobile.png'),fullPage:true});
  await page.getByRole('button',{name:'Tạo lượt luyện tập'}).click();
  await page.getByRole('radio',{name:'404',exact:true}).check();
  await page.getByRole('button',{name:'Nộp lượt luyện tập'}).click();
  await expect(page.getByRole('heading',{name:'Kết quả: 1 / 1 câu đúng'})).toBeVisible();
  expect(submission.answers).toEqual([{question_id:'question-1',selected:['a']}]);
});

test('student submits an appeal from a result and explains an alert', async ({page}) => {
  await fixture(page);
  const requests: any[] = [];
  await routes(page,'**/api/v1/attempts/attempt-1/result',() => ({data:{id:'attempt-1',exam_id:'exam-1',exam_title:review.exam_title,status:'submitted',score:0,max_score:1,show_answers:true,questions:[{...question,order_index:0,points_awarded:0,points:1,is_correct:false}]}}));
  await routes(page,'**/api/v1/learning/**',(url,method,body) => {
    if (method === 'POST') { requests.push(body); return {data:review}; }
    if (url.endsWith('/alerts')) return {data:[{id:'event-1',attempt_id:'attempt-1',exam_title:review.exam_title,message:'Nhìn ra ngoài vùng làm bài',event_type:'gaze_away',occurred_at:'2026-11-29T01:00:00Z',status:'NEW',review_note:null,request_id:requests.length > 1 ? 'review-2' : null}],meta:{total:1,page:1,limit:20}};
    return {data:[],meta:{total:0,page:1,limit:20}};
  });
  await page.goto('/student/attempts/attempt-1/result');
  await page.getByRole('button',{name:'Yêu cầu phúc khảo câu này'}).click();
  await page.getByLabel('Lý do phúc khảo').fill('Em đề nghị kiểm tra lại đáp án đã lưu.');
  await page.getByRole('button',{name:'Gửi yêu cầu',exact:true}).click();
  await expect(page.getByRole('status').filter({hasText:'Đã gửi yêu cầu'})).toBeVisible();
  expect(requests[0].kind).toBe('GRADE'); expect(requests[0].question_id).toBe('question-1');
  await page.getByRole('link',{name:'Xem cảnh báo & giải trình'}).click();
  await page.getByRole('button',{name:'Báo giám sát sai',exact:true}).click();
  await page.getByLabel('Nội dung giải trình').fill('Em nhìn sang bên vì giảng viên gọi.');
  await page.getByRole('button',{name:'Gửi yêu cầu',exact:true}).click();
  await expect(page.getByText('Đã gửi giải trình.',{exact:false})).toBeVisible();
  expect(requests[1].kind).toBe('PROCTOR'); expect(requests[1].event_id).toBe('event-1');
});

test('teacher reviews an appeal and sees the score history', async ({page},info) => {
  await fixture(page,'teacher'); await page.emulateMedia({colorScheme:'dark'});
  let decision: any, resolved = false;
  await routes(page,'**/api/v1/learning/**',(url,method,body) => {
    if (method === 'POST') { decision = body; resolved = true; return {data:{...review,status:'ACCEPTED'}}; }
    return {data:[resolved ? {...review,status:'ACCEPTED',previous_points:'0',revised_points:'0.5',response:decision.response,reviewer_name:'Giảng viên'} : review],meta:{total:1,page:1,limit:20}};
  });
  await page.goto('/dashboard/reviews');
  await expect(page.getByRole('link',{name:'Xem bài làm và đáp án'})).toHaveAttribute('href','/dashboard/exams/exam-1/grade/attempt-1');
  await page.getByLabel('Điểm sau phúc khảo').fill('0.5');
  await page.getByLabel('Phản hồi cho sinh viên').fill('Đã xem lại bài làm và bổ sung nửa điểm.');
  await page.getByRole('button',{name:'Lưu kết luận'}).click();
  await expect(page.getByText('Điểm khi xử lý: 0 → 0.5')).toBeVisible();
  expect(decision.points).toBe(0.5); expect(decision.expected_points).toBe('0');
  await page.screenshot({path:info.outputPath('review-teacher-dark.png'),fullPage:true});
});

test('teacher edits and publishes a recording summary', async ({page},info) => {
  await fixture(page,'teacher');
  const folder = info.outputPath('media'); fs.mkdirSync(folder,{recursive:true});
  const python = path.resolve('backend/.venv',process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python');
  const ffmpeg = execFileSync(python,['-c','import imageio_ffmpeg; print(imageio_ffmpeg.get_ffmpeg_exe())'],{windowsHide:true}).toString().trim();
  const media = path.join(folder,'lesson.mp4');
  execFileSync(ffmpeg,['-nostdin','-y','-f','lavfi','-i','color=c=teal:s=320x180:d=2','-f','lavfi','-i','anullsrc=r=16000:cl=mono','-t','2','-c:v','libx264','-pix_fmt','yuv420p','-c:a','aac','-movflags','+faststart',media],{stdio:'ignore',windowsHide:true});
  let content = structuredClone(summaryContent), version = 1, status = 'DRAFT';
  await routes(page,'**/api/v1/recordings/recording-1**',(url,method,body) => {
    if (url.endsWith('/publication')) { status = body.publish ? 'PUBLISHED' : 'DRAFT'; version++; return {data:{status}}; }
    if (url.endsWith('/summary') && method === 'PUT') { content = body.content; version++; return {data:{status:'DRAFT'}}; }
    if (url.endsWith('/summary')) return {data:{summary:{status,version,content,transcript:'[0s] HTTP là giao thức trao đổi dữ liệu. Mã 404 cho biết không tìm thấy tài nguyên.',source:'recording',published_at:null},can_manage:true,can_generate:true,audio_available:true,can_retry:false}};
    if (url.endsWith('/playback')) return {data:{media_path:'/recordings/recording-1/media?ticket=test-fixture',expires_at:new Date(Date.now()+300000).toISOString()}};
    return {data:{id:'recording-1',live_class_id:'class-1',status:'PUBLISHED',duration_seconds:2,session:{title:'Bài học HTTP',teacher_name:'Giảng viên',scheduled_start:'2026-11-29T01:00:00Z'}}};
  });
  await page.route('**/recordings/recording-1/media?**',route => route.fulfill({contentType:'video/mp4',body:fs.readFileSync(media),headers:{'access-control-allow-origin':'*'}}));
  await page.goto('/live-class/class-1/recordings/recording-1');
  await expect(page.getByRole('heading',{name:'Tóm tắt & ôn tập buổi học'})).toBeVisible();
  await page.getByRole('button',{name:'Chỉnh sửa bản nháp'}).click();
  await page.getByRole('textbox',{name:'Tổng quan',exact:true}).fill('Giảng viên đã kiểm tra bài học về HTTP và mã phản hồi.');
  await page.getByRole('button',{name:'Lưu bản nháp',exact:true}).click();
  await expect(page.getByText('Giảng viên đã kiểm tra bài học về HTTP và mã phản hồi.',{exact:true})).toBeVisible();
  await page.getByRole('button',{name:'Duyệt & chia sẻ với sinh viên'}).click();
  await expect(page.getByText('Đã chia sẻ với sinh viên',{exact:true})).toBeVisible();
  expect(version).toBe(3);
  await page.getByText('Xem gợi ý trả lời',{exact:true}).click();
  await expect(page.getByText('Không tìm thấy tài nguyên.',{exact:true})).toBeVisible();
  await page.setViewportSize({width:390,height:844});
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
  await page.screenshot({path:info.outputPath('lesson-summary-mobile.png'),fullPage:true});
});
