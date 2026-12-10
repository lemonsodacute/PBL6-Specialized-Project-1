/** Local course photos, selected by subject rather than an arbitrary class ID. */
export function courseImage(name: string) {
  const subject = name.normalize('NFD').replace(/[\u0300-\u036f]/g, '').replace(/[đĐ]/g, 'd').toLowerCase();
  const topic = /\bai\b|proctor|tri tue|artificial intelligence|machine learning|deep learning|hoc may/.test(subject) ? 'ai'
    : /an toan thong tin|bao mat|an ninh|security|cryptograph/.test(subject) ? 'security'
    : /co so du lieu|database|\bsql\b|du lieu lon|big data/.test(subject) ? 'database'
    : /mang may tinh|network|truyen thong|dien toan dam may|cloud/.test(subject) ? 'network'
    : /phan mem|kiem thu|software/.test(subject) ? 'software'
    : /\bweb\b|html|css|front.?end/.test(subject) ? 'web'
    : /lap trinh|programming|python|java|javascript|typescript|\bapi\b|\brest\b|c\+\+|c#|giai thuat|algorithm|cau truc du lieu/.test(subject) ? 'code'
    : 'general';
  return `/images/courses/${topic}.webp`;
}
