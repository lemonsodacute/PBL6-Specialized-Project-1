import {test,expect,type Page} from '@playwright/test';
import {uiSession} from './ui-fixtures';
import type {ProctorNotificationSummary} from '../../types';
const headers={'access-control-allow-origin':'http://localhost:3000','access-control-allow-credentials':'true','access-control-allow-headers':'authorization,content-type','access-control-allow-methods':'GET,PATCH,OPTIONS'};
const exam='33333333-3333-4333-8333-333333333333',attempt='22222222-2222-4222-8222-222222222222';
async function setup(page:Page,role='student',size=18){
  const session=await uiSession(page,role);await page.context().addCookies([{name:'auth_token',value:`fixture.${Buffer.from(JSON.stringify({role})).toString('base64url')}.signature`,url:'http://localhost:3000'}]);
  const state={rows:Array.from({length:size},(_,index)=>({id:`00000000-0000-4000-8000-${String(index+1).padStart(12,'0')}`,type:index%2?'exam_summary':'violation_alert',title:`Thông báo ${String(index+1).padStart(2,'0')}`,message:'Nội dung đã lưu trên máy chủ dành cho người nhận.',is_read:index%3===0,created_at:new Date(Date.now()-(index+2)*60_000).toISOString(),severity:null,related_exam_id:null as string|null,related_attempt_id:null as string|null,related_student_id:null as string|null})),queries:[] as URLSearchParams[],reads:[] as string[],allReads:0,failList:false,failWrites:false,holdList:null as Promise<void>|null,holdCount:null as Promise<void>|null};
  await page.route('**/api/v1/notifications**',async route=>{
    const request=route.request();if(request.method()==='OPTIONS')return route.fulfill({status:204,headers});
    const url=new URL(request.url());
    if(url.pathname.endsWith('/unread-count')){const count=state.rows.filter(row=>!row.is_read).length;const gate=state.holdCount;state.holdCount=null;if(gate)await gate;return route.fulfill({headers,json:{data:{count}}});}
    if(request.method()==='PATCH'){
      if(state.failWrites)return route.fulfill({status:503,headers,json:{error:{code:'SAVE_FAILED',message:'Internal database detail'}}});
      if(url.pathname.endsWith('/read-all')){state.allReads++;state.rows.forEach(row=>{row.is_read=true;});return route.fulfill({headers,json:{data:{updated:state.rows.length}}});}
      const id=url.pathname.split('/').at(-2)!;state.reads.push(id);const row=state.rows.find(row=>row.id===id);if(row)row.is_read=true;return route.fulfill({headers,json:{data:row}});
    }
    state.queries.push(url.searchParams);
    if(state.failList)return route.fulfill({status:503,headers,json:{error:{code:'READ_FAILED',message:'Internal database detail'}}});
    const matching=state.rows.filter(row=>(!url.searchParams.get('type')||row.type===url.searchParams.get('type'))&&(!url.searchParams.get('is_read')||String(row.is_read)===url.searchParams.get('is_read'))),n=Number(url.searchParams.get('page')||1),limit=Number(url.searchParams.get('limit')||20);
    const json=JSON.parse(JSON.stringify({data:matching.slice((n-1)*limit,n*limit),meta:{total:matching.length,page:n,limit}}));const gate=state.holdList;state.holdList=null;if(gate)await gate;return route.fulfill({headers,json});
  });return {state,session};
}
const panel=(page:Page)=>page.getByRole('region',{name:'Thông báo',exact:true});
for(const role of ['student','teacher','admin'])for(const width of [375,768,1440])test(`${role} compact bell fits ${width}px and uses only eight recent notifications`,async({page},info)=>{
  await page.setViewportSize({width,height:650});const {state}=await setup(page,role);const errors:string[]=[];page.on('pageerror',e=>errors.push(e.message));
  await page.goto(role==='student'?'/student':`/${role}/settings`);const trigger=page.getByRole('button',{name:'Thông báo, 12 chưa đọc'});await expect(trigger).toBeVisible({timeout:45_000});expect(state.queries).toHaveLength(0);
  await trigger.focus();await page.keyboard.press('Enter');const pop=panel(page);await expect(pop.getByRole('heading',{name:'Thông báo',exact:true})).toBeFocused();await expect(pop.locator('button:has(time)')).toHaveCount(8);
  await expect(pop.getByRole('combobox')).toHaveCount(0);await expect(pop.getByRole('search')).toHaveCount(0);await expect(pop.getByRole('navigation')).toHaveCount(0);await expect(pop.getByText(/Hiển thị|Mỗi trang/)).toHaveCount(0);await expect(pop.getByRole('link',{name:'Xem tất cả thông báo'})).toHaveAttribute('href','/notifications');
  expect(state.queries.at(-1)?.get('limit')).toBe('8');expect(state.queries.at(-1)?.get('page')).toBe('1');expect(await pop.evaluate(node=>node.parentElement?.tagName)).toBe('BODY');
  const anchor=(await trigger.boundingBox())!,box=(await pop.boundingBox())!;expect(box.x).toBeGreaterThanOrEqual(16);expect(box.x+box.width).toBeLessThanOrEqual(width-16+1);expect(box.y).toBeCloseTo(anchor.y+anchor.height+10,0);expect(box.height).toBeLessThanOrEqual(520);expect(box.y+box.height).toBeLessThanOrEqual(650-16+1);expect(await pop.evaluate(node=>node.scrollHeight<=node.clientHeight+1)).toBe(true);expect(await pop.locator('[data-notification-list]').evaluate(node=>node.scrollHeight>node.clientHeight)).toBe(true);
  await page.keyboard.press('Tab');await expect(pop.getByRole('button',{name:'Đánh dấu tất cả đã đọc'})).toBeFocused();await page.screenshot({path:info.outputPath(`${role}-${width}-bell.png`)});await page.keyboard.press('Escape');await expect(pop).toHaveCount(0);await expect(trigger).toBeFocused();expect(errors).toEqual([]);
});
test('all-read writes once and updates badge and visible rows without navigation',async({page})=>{
  const {state}=await setup(page);await page.goto('/student/classes?q=lop&page=2');const trigger=page.getByRole('button',{name:'Thông báo, 12 chưa đọc'});await trigger.click();await expect(panel(page).locator('button:has(time)')).toHaveCount(8);
  await panel(page).getByRole('button',{name:'Đánh dấu tất cả đã đọc'}).click();await expect(page.getByRole('button',{name:'Thông báo',exact:true})).toBeVisible();await expect(panel(page).getByLabel('Chưa đọc')).toHaveCount(0);await expect(panel(page).locator('button:has(time)')).toHaveCount(8);expect(state.allReads).toBe(1);await expect(page).toHaveURL(/q=lop&page=2/);await expect(panel(page).getByRole('button',{name:'Đánh dấu tất cả đã đọc'})).toBeDisabled();
});
test('old list and count requests cannot undo a completed all-read operation',async({page})=>{
  const {state}=await setup(page);await page.goto('/student');await expect(page.getByRole('button',{name:'Thông báo, 12 chưa đọc'})).toBeVisible();
  let listRelease!:()=>void,countRelease!:()=>void;state.holdList=new Promise(resolve=>{listRelease=resolve;});state.holdCount=new Promise(resolve=>{countRelease=resolve;});
  await page.getByRole('button',{name:'Thông báo, 12 chưa đọc'}).click();await expect(panel(page).getByRole('status',{name:'Đang tải thông báo'})).toBeVisible();await expect.poll(()=>state.queries.length).toBe(1);
  await panel(page).getByRole('button',{name:'Đánh dấu tất cả đã đọc'}).click();await expect(panel(page).locator('button:has(time)')).toHaveCount(8);listRelease();countRelease();await expect.poll(()=>state.allReads).toBe(1);await expect(panel(page).getByLabel('Chưa đọc')).toHaveCount(0);await expect(page.getByRole('button',{name:'Thông báo',exact:true})).toBeVisible();
});
test('failed writes keep items unread and show a safe retry message',async({page})=>{
  const {state}=await setup(page);state.failWrites=true;await page.goto('/student');await page.getByRole('button',{name:'Thông báo, 12 chưa đọc'}).click();await panel(page).getByRole('button',{name:/Thông báo 02/}).click();await expect(panel(page).getByRole('alert')).toContainText('Không thể đánh dấu thông báo đã đọc');await expect(page.getByRole('button',{name:'Thông báo, 12 chưa đọc'})).toBeVisible();expect(state.reads).toHaveLength(0);await expect(panel(page)).not.toContainText('Internal database');
  state.failWrites=false;await panel(page).getByRole('button',{name:/Thông báo 02/}).click();await expect(page.getByRole('button',{name:'Thông báo, 11 chưa đọc'})).toBeVisible();expect(state.reads).toHaveLength(1);await expect(panel(page).getByRole('alert')).toHaveCount(0);
});
test('empty and failed inboxes stay compact and never show filters or fabricated rows',async({page})=>{
  const {state}=await setup(page,'student',0);await page.goto('/student');await page.getByRole('button',{name:'Thông báo',exact:true}).click();await expect(panel(page).getByText('Chưa có thông báo mới.')).toBeVisible();expect((await panel(page).boundingBox())!.height).toBeLessThan(280);await expect(page.locator('.notification-count')).toHaveCount(0);
  await page.keyboard.press('Escape');state.failList=true;await page.getByRole('button',{name:'Thông báo',exact:true}).click();await expect(panel(page).getByRole('alert')).toContainText('Không thể tải thông báo.');await expect(panel(page).locator('button:has(time)')).toHaveCount(0);state.failList=false;await panel(page).getByRole('button',{name:'Thử lại'}).click();await expect(panel(page).getByText('Chưa có thông báo mới.')).toBeVisible();await expect(panel(page).getByRole('combobox')).toHaveCount(0);
});
test('full inbox owns filters and pagination while global unread badge stays independent',async({page})=>{
  const {state}=await setup(page,'student',65);await page.goto('/notifications');const main=page.getByRole('main');await expect(main.getByText('Hiển thị 1–20 trên 65 kết quả')).toBeVisible({timeout:45_000});await main.getByRole('button',{name:'Trang sau',exact:true}).click();await expect(main.getByText('Hiển thị 21–40 trên 65 kết quả')).toBeVisible();await main.getByRole('combobox',{name:'Trạng thái đọc'}).selectOption('false');await main.getByRole('combobox',{name:'Loại thông báo'}).selectOption('exam_summary');await expect.poll(()=>state.queries.at(-1)?.get('type')).toBe('exam_summary');await expect(main.getByText('Hiển thị 1–20 trên 21 kết quả')).toBeVisible();await expect(page.getByRole('button',{name:'Thông báo, 43 chưa đọc'})).toBeVisible();await expect(main.getByRole('combobox',{name:'Số kết quả mỗi trang'})).toHaveCount(0);await main.getByRole('button',{name:'Trang sau',exact:true}).click();await expect(main.getByText('Hiển thị 21–21 trên 21 kết quả')).toBeVisible();await main.getByRole('button',{name:'Đánh dấu tất cả đã đọc'}).click();await expect(main.getByText('Không có thông báo phù hợp với bộ lọc.')).toBeVisible();await expect(page.getByRole('button',{name:'Thông báo',exact:true})).toBeVisible();expect(state.allReads).toBe(1);
});
test('badge caps at 99+ and footer Tab exits back to header controls',async({page})=>{
  const {state}=await setup(page,'teacher',150);state.rows.forEach(row=>{row.is_read=false;});await page.goto('/dashboard');const trigger=page.getByRole('button',{name:'Thông báo, 150 chưa đọc'});await expect(trigger).toBeVisible();await expect(trigger).toContainText('99+');await trigger.click();await panel(page).getByRole('link',{name:'Xem tất cả thông báo'}).focus();await page.keyboard.press('Tab');await expect(panel(page)).toHaveCount(0);await expect(page.getByRole('button',{name:/^Tài khoản của/})).toBeFocused();
});
test('320px dark inbox and compact popover remain readable inside the viewport',async({page},info)=>{
  await page.setViewportSize({width:320,height:650});await setup(page,'student',45);await page.goto('/notifications');const main=page.getByRole('main');await expect(main.getByText('Hiển thị 1–20 trên 45 kết quả')).toBeVisible({timeout:45_000});await page.evaluate(()=>document.documentElement.dataset.theme='dark');expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(320);await page.screenshot({path:info.outputPath('notifications-320-dark-full.png'),fullPage:true});
  await page.getByRole('button',{name:'Thông báo, 30 chưa đọc'}).click();await expect(panel(page).locator('button:has(time)')).toHaveCount(8);const box=(await panel(page).boundingBox())!;expect(box.x).toBeGreaterThanOrEqual(16);expect(box.x+box.width).toBeLessThanOrEqual(304);expect(box.height).toBeLessThanOrEqual(520);await page.screenshot({path:info.outputPath('notifications-320-dark-bell.png')});await panel(page).getByRole('link',{name:'Xem tất cả thông báo'}).click();await expect(panel(page)).toHaveCount(0);await expect(main.getByText('Hiển thị 1–20 trên 45 kết quả')).toBeVisible();
});
test('student termination notification opens the owned result route instead of teacher monitoring',async({page})=>{
  const {state}=await setup(page);const row=state.rows[1];row.type='attempt_terminated';row.related_attempt_id=attempt;row.related_exam_id=exam;await page.goto('/student');await page.getByRole('button',{name:'Thông báo, 12 chưa đọc'}).click();await panel(page).getByRole('button',{name:/Thông báo 02/}).click();await expect(page).toHaveURL(new RegExp(`/student/attempts/${attempt}/result$`),{timeout:45_000});expect(state.reads).toEqual([row.id]);
});
for(const role of ['student','teacher','admin'])test(`${role} navigates through the real role-appropriate target metadata`,async({page})=>{
  const {state,session}=await setup(page,role);const row=state.rows[1];row.type=role==='student'?'student_card_update':role==='teacher'?'violation_alert':'profile_verification_request';row.related_exam_id=exam;row.related_attempt_id=attempt;row.related_student_id=session.user.id;
  await page.goto(role==='student'?'/student':'/dashboard');await page.getByRole('button',{name:'Thông báo, 12 chưa đọc'}).click();await panel(page).getByRole('button',{name:/Thông báo 02/}).click();await expect(page).toHaveURL(role==='student'?/\/student\/profile#identity-heading$/:role==='teacher'?new RegExp(`/dashboard/monitor/${exam}/${attempt}$`):new RegExp(`/dashboard/users\\?student_id=${session.user.id}`),{timeout:45_000});expect(state.reads).toEqual([row.id]);
});

test('grouped AI notification shows incident totals and opens the exact student history', async ({page}) => {
  const {state} = await setup(page, 'teacher', 2);
  const student = {id:'44444444-4444-4444-8444-444444444444',full_name:'Nguyễn An',student_code:'SV001'};
  const timestamp = new Date(Date.now()-90_000).toISOString();
  const summary: ProctorNotificationSummary = {student_name:student.full_name,exam_title:'Kiểm thử phần mềm',
    total:3,by_type:{object_phone:2,face_not_detected:1},highest_severity:'high',last_seen:timestamp};
  const row = state.rows[1];
  Object.assign(row, {type:'violation_alert',related_exam_id:exam,related_attempt_id:attempt,
    related_student_id:student.id,proctor_updated_at:timestamp,proctor_summary:summary});
  const examData = {id:exam,status:'ongoing',end_time:new Date(Date.now()+3_600_000).toISOString()};
  await page.route(`**/api/v1/exams/${exam}`, route=>route.fulfill({headers,json:{data:examData}}));
  await page.route(`**/api/v1/proctoring/attempts/${attempt}/timeline?**`, route=>route.fulfill({headers,json:{data:{
    exam_id:exam,attempt_id:attempt,student,status:'in_progress',entries:[],total_events:0,truncated:false,
  }}}));
  let studentFilter = '';
  await page.route(`**/api/v1/proctoring/exams/${exam}/report?**`, route=>{
    studentFilter = new URL(route.request().url()).searchParams.get('student_id') ?? '';
    return route.fulfill({headers,json:{data:{
      exam_id:exam,exam_title:summary.exam_title,is_simulated:false,exam:{...examData,classes:[]},
      summary:{total:0},types:[],students_requiring_review:[],attempts:[],total_attempts:0,
    }}});
  });
  await page.goto('/notifications');
  const item = page.getByRole('button', {name:/Nguyễn An.*3 cảnh báo AI/});
  await expect(item).toContainText('Phát hiện điện thoại × 2');
  await expect(item).toContainText('Không phát hiện khuôn mặt × 1');
  await expect(item).toContainText('Mức cao nhất · Cao');
  await expect(item.locator('time')).toHaveAttribute('datetime', timestamp);
  const read = page.waitForRequest(request=>request.method()==='PATCH' && request.url().includes(`${row.id}/read`));
  await item.click();
  expect(new URL((await read).url()).searchParams.get('seen_at')).toBe(timestamp);
  await expect(page).toHaveURL(new RegExp(`/dashboard/monitor/${exam}/${attempt}\\?view=report&student_id=${student.id}$`));
  await expect(page.getByRole('dialog',{name:'Dòng thời gian sinh viên'})).toContainText(student.full_name);
  await expect.poll(()=>studentFilter).toBe(student.id);
});

for (const role of ['teacher','student']) test(role+' opens the exact explanation from the bell', async ({page})=>{
  const {state}=await setup(page,role,2);
  const reviewId='55555555-5555-4555-8555-555555555555';
  Object.assign(state.rows[1],{type:'proctor_review',related_review_id:reviewId,title:'Giải trình cần xem'});
  await page.route('**/api/v1/learning/reviews**',route=>{
    const params=new URL(route.request().url()).searchParams;
    const matches=params.get('review_id')===reviewId && params.get('kind')==='PROCTOR' && !params.has('status');
    const data=matches?[{id:reviewId,kind:'PROCTOR',status:'ACCEPTED',attempt_id:attempt,exam_id:exam,
      student_name:'Sinh viên',student:{full_name:'Sinh viên'},exam_title:'Đề kiểm thử',target_label:'Cảnh báo',
      reason:'Đúng nội dung giải trình đã chọn',response:'Đã xem xét',created_at:new Date().toISOString()}]:[];
    return route.fulfill({headers,json:{data,meta:{total:data.length,page:1,limit:20}}});
  });
  await page.goto(role==='student'?'/student':'/teacher/settings');
  await page.getByRole('button',{name:'Thông báo, 1 chưa đọc'}).click();
  await panel(page).getByText('Giải trình cần xem').click();
  await expect(page).toHaveURL(new RegExp('/'+(role==='student'?'student':'dashboard')+'/reviews[?]tab=proctor&review='+reviewId));
  await expect(page.getByText('Đúng nội dung giải trình đã chọn')).toBeVisible();
  expect(state.reads).toEqual([state.rows[1].id]);
});
