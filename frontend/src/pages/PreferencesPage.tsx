import { useEffect, useState, type FormEvent } from "react";
import { getPreferences, updatePreferences } from "../api/preferences";
import { errorMessage } from "../api/client";
import type { LearnerPreferences } from "../api/types";
import { Alert, Button, Card, PageContainer, Spinner } from "../components/ui";

const defaults: LearnerPreferences = {
  learning_styles: [], difficulty_level: "intermediate", explanation_style: "step_by_step",
  answer_length: "medium", preferred_language: "en", subjects_of_interest: [],
  learning_goals: [], daily_study_minutes: 30,
};
const styles: { value: LearnerPreferences["learning_styles"][number]; label: string; detail: string }[] = [
  { value: "visual", label: "Visual", detail: "Bullets, tables and text diagrams" },
  { value: "auditory", label: "Conversational", detail: "Natural explanations that read well aloud" },
  { value: "reading_writing", label: "Reading and writing", detail: "Organised prose and short headings" },
  { value: "kinesthetic", label: "Hands-on", detail: "Small exercises and practice tasks" },
];

export default function PreferencesPage() {
  const [value, setValue] = useState<LearnerPreferences>(defaults);
  const [subjects, setSubjects] = useState("");
  const [goals, setGoals] = useState("");
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);

  useEffect(() => {
    const ctrl = new AbortController();
    getPreferences(ctrl.signal).then((p) => {
      setValue(p); setSubjects(p.subjects_of_interest.join(", ")); setGoals(p.learning_goals.join("\n"));
    }).catch((e) => { if ((e as Error).name !== "AbortError") setError(errorMessage(e)); })
      .finally(() => { if (!ctrl.signal.aborted) setLoading(false); });
    return () => ctrl.abort();
  }, []);

  const toggleStyle = (style: LearnerPreferences["learning_styles"][number]) => {
    setValue((v) => ({ ...v, learning_styles: v.learning_styles.includes(style)
      ? v.learning_styles.filter((x) => x !== style) : [...v.learning_styles, style] }));
  };

  const save = async (e: FormEvent) => {
    e.preventDefault(); setSaving(true); setError(null); setSaved(false);
    const payload = { ...value,
      subjects_of_interest: subjects.split(",").map((x) => x.trim()).filter(Boolean),
      learning_goals: goals.split("\n").map((x) => x.trim()).filter(Boolean),
    };
    try { const result = await updatePreferences(payload); setValue(result); setSubjects(result.subjects_of_interest.join(", "));
      setGoals(result.learning_goals.join("\n")); setSaved(true); }
    catch (err) { setError(errorMessage(err)); }
    finally { setSaving(false); }
  };

  if (loading) return <PageContainer title="Learning preferences"><div className="flex justify-center py-12"><Spinner /></div></PageContainer>;

  return (
    <PageContainer title="Learning preferences" subtitle="Tell KLS how you prefer to learn. These settings personalise direct LLM answers and document-grounded explanations.">
      {error && <Alert>{error}</Alert>}
      {saved && <Alert kind="success">Preferences saved. They will be used in your next response.</Alert>}
      <form onSubmit={save} className="space-y-4">
        <Card title="How you learn">
          <p className="mb-3 text-xs text-slate-500">Choose any styles that help you. KLS combines the selected preferences.</p>
          <div className="grid gap-3 sm:grid-cols-2">
            {styles.map((s) => <label key={s.value} className="flex cursor-pointer items-start gap-3 rounded-lg border border-slate-200 p-3">
              <input type="checkbox" checked={value.learning_styles.includes(s.value)} onChange={() => toggleStyle(s.value)} className="mt-1" />
              <span><span className="block text-sm font-medium">{s.label}</span><span className="block text-xs text-slate-500">{s.detail}</span></span>
            </label>)}
          </div>
        </Card>
        <Card title="Answer style">
          <div className="grid gap-3 sm:grid-cols-2">
            <label className="block text-sm">Difficulty level<select value={value.difficulty_level} onChange={(e) => setValue({ ...value, difficulty_level: e.target.value as LearnerPreferences["difficulty_level"] })} className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2"><option value="beginner">Beginner</option><option value="intermediate">Intermediate</option><option value="advanced">Advanced</option></select></label>
            <label className="block text-sm">Explanation style<select value={value.explanation_style} onChange={(e) => setValue({ ...value, explanation_style: e.target.value as LearnerPreferences["explanation_style"] })} className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2"><option value="concise">Concise</option><option value="detailed">Detailed</option><option value="step_by_step">Step by step</option><option value="analogy_based">Analogy based</option></select></label>
            <label className="block text-sm">Answer length<select value={value.answer_length} onChange={(e) => setValue({ ...value, answer_length: e.target.value as LearnerPreferences["answer_length"] })} className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2"><option value="short">Short</option><option value="medium">Medium</option><option value="long">Long</option></select></label>
            <label className="block text-sm">Preferred language<select value={value.preferred_language} onChange={(e) => setValue({ ...value, preferred_language: e.target.value })} className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2"><option value="en">English</option><option value="hi">Hindi</option><option value="kn">Kannada</option><option value="ta">Tamil</option><option value="te">Telugu</option><option value="ml">Malayalam</option><option value="mr">Marathi</option><option value="bn">Bengali</option><option value="gu">Gujarati</option><option value="ur">Urdu</option></select></label>
            <label className="block text-sm">Daily study time (minutes)<input type="number" min={5} max={600} value={value.daily_study_minutes} onChange={(e) => setValue({ ...value, daily_study_minutes: Number(e.target.value) })} className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2" /></label>
          </div>
        </Card>
        <Card title="Your interests and goals">
          <label className="block text-sm font-medium">Subjects of interest <span className="font-normal text-slate-500">(comma separated)</span><input value={subjects} onChange={(e) => setSubjects(e.target.value)} placeholder="e.g. Machine Learning, Databases, Cloud Computing" className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm" /></label>
          <label className="mt-3 block text-sm font-medium">Learning goals <span className="font-normal text-slate-500">(one per line)</span><textarea rows={3} value={goals} onChange={(e) => setGoals(e.target.value)} placeholder="e.g. Prepare for semester exams&#10;Understand machine learning fundamentals" className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm" /></label>
        </Card>
        <div className="flex justify-end"><Button type="submit" loading={saving}>Save preferences</Button></div>
      </form>
    </PageContainer>
  );
}
