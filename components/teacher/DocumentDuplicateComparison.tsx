import { Badge, Button, Modal } from '@/components/ui';
import { QuestionImages } from '@/components/questions/QuestionImages';
import type { DocumentDraft } from '@/lib/question-documents';

export function DocumentDraftAnswers({ draft }: { draft: DocumentDraft }) {
  const multipleChoice = draft.type.startsWith('mcq_');
  const marked = multipleChoice && draft.answers.length > 0 && draft.answers.every(answer => draft.options.includes(answer));
  return <>
    {!!draft.options.length && <ol className="document-options" type="A" role="list">
      {draft.options.map((option, index) => <li key={index} data-correct={draft.answers.includes(option)}>
        <span>{option}</span>{draft.answers.includes(option) && <Badge tone="success">Đáp án đúng</Badge>}
      </li>)}
    </ol>}
    {!marked && <p className="document-answer"><strong>{multipleChoice ? 'Đáp án đúng' : 'Đáp án mẫu'}:</strong> {draft.answers.join(' · ') || 'Chưa có — cần bổ sung'}</p>}
  </>;
}

type ComparisonQuestion = { draft: DocumentDraft; number: number; problems: string[] };

export function DocumentDuplicateComparison({ questions, disabled, onClose, onKeep }: {
  questions: [ComparisonQuestion, ComparisonQuestion]; disabled: boolean;
  onClose: () => void; onKeep: (keepId: string, uncheckId: string) => void;
}) {
  return <Modal open title={`So sánh Câu ${questions[0].number} và Câu ${questions[1].number}`}
    size="extra-large" className="document-duplicate-modal" onClose={onClose} descriptionId="document-duplicate-instruction">
    <div className="document-duplicate-comparison">
      <p id="document-duplicate-instruction" className="field-helper">Chọn câu muốn giữ. Câu còn lại sẽ được bỏ chọn.</p>
      <div className="document-duplicate-columns" tabIndex={0}>
        {questions.map(({ draft, number, problems }) => <section className="document-duplicate-preview" key={draft.id} aria-label={`Câu ${number}`}>
          <h3>Câu {number}</h3>
          <p className="document-duplicate-stem">{draft.content}</p>
          {!disabled && <QuestionImages images={draft.images?.map(image => ({ ...image, preview_url: image.temp_url }))} />}
          <DocumentDraftAnswers draft={draft} />
          {draft.explanation && <p className="document-answer"><strong>Giải thích:</strong> {draft.explanation}</p>}
          {problems.map(problem => <p className="document-warning" key={problem}>{problem}</p>)}
        </section>)}
      </div>
      <div className="document-duplicate-actions">
        {questions.map(({ draft, number }, index) => <Button type="button" variant="outline" key={draft.id} disabled={disabled}
          onClick={() => onKeep(draft.id, questions[index === 0 ? 1 : 0].draft.id)}>Giữ Câu {number}</Button>)}
      </div>
    </div>
  </Modal>;
}
