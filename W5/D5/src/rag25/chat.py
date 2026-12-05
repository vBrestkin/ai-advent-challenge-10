"""A session uses the Week 3 task card and history, with fresh citations every turn."""
import json

from agent11.layers import Layers, empty_memory
from agent11.store import Store

REWRITE = (
    'Верни JSON {"query": "один самостоятельный поисковый вопрос"}. '
    'Преобразуй только последний вопрос. Если в нём уже явно назван объект архива, верни его дословно. '
    'Иначе замени местоимение или пропущенный объект на название из ближайших реплик. '
    'Цель и правила карточки используй только для выбора объекта. Не дописывай цель, правила, старые ответы, '
    'другие вопросы, предполагаемый ответ, время или условия, которых нет в исходной фразе. '
    'Пример: раньше обсуждали график хранилища. «А во сколько она начинается?» → '
    '«Во сколько начинается плановая сверка Янтарного хранилища?»'
)

def brief_hits(hits):
    return [{key: hit[key] for key in ("chunk_id", "source", "section", "score")} for hit in hits]


class Chat:
    def __init__(self, database, model, grounder, retriever):
        self.store = Store(database)
        self.layers = Layers(self.store)
        self.model = model
        self.grounder = grounder
        self.retriever = retriever

    def __enter__(self):
        return self

    def __exit__(self, *unused):
        self.store.close()

    def create(self, goal, constraints):
        memory = empty_memory()
        memory["working"] = {"goal": goal, "constraints": constraints}
        return self.layers.create(goal, memory)

    def _memory(self, sid):
        record = self.layers.load(sid)
        if record is None:
            raise KeyError("Неизвестный диалог")
        return record["memory"]

    def state(self, sid):
        memory = self._memory(sid)
        history = memory["short"]
        clarified = []
        for message in history:
            if message["role"] == "assistant" and (turn := json.loads(message["content"]))["sources"]:
                clarified.append({"answer": turn["answer"], "sources": turn["sources"]})
        return {"task": {**memory["working"], "clarified": clarified}, "history": history}

    def _standalone(self, question, state):
        # Only the answer text from earlier turns goes into the rewrite. Past quotes
        # stay in SQLite and never count as evidence for the new answer.
        history = [{"role": m["role"], "content": json.loads(m["content"])["answer"] if
                    m["role"] == "assistant" else m["content"]} for m in state["history"][-12:]]
        if not history:
            return question
        task = {**state["task"], "clarified": [x["answer"] for x in state["task"]["clarified"][-4:]]}
        raw = self.model.ask([
            {"role": "system", "content": REWRITE},
            {"role": "user", "content": json.dumps({"task": task, "history": history, "question": question},
                                                    ensure_ascii=False)},
        ], max_tokens=220, json_mode=True)
        cursor = json.loads(raw)
        query = cursor.get("query") if isinstance(cursor, dict) else None
        if not isinstance(query, str) or not 1 <= len(query.strip()) <= 1000:
            raise ValueError("Модель вернула некорректный поисковый вопрос")
        if query.count("?") > max(1, question.count("?")):
            return question
        return query.strip()

    def ask(self, sid, question):
        if not isinstance(question, str) or not 1 <= len(question.strip()) <= 1000:
            raise ValueError("Нужен вопрос длиной от 1 до 1000 символов")
        question = question.strip()
        state = self.state(sid)
        query = self._standalone(question, state)
        raw = self.retriever(question)
        improved = raw if query == question else self.retriever(query)
        grounded = self.grounder.answer(query, hits=improved)
        turn = {key: grounded[key] for key in ("status", "answer", "sources")}
        turn.update(question=question, query=query,
                    raw_hits=brief_hits(raw), rewritten_hits=brief_hits(improved))
        self.layers.save_dialogue(sid, state["history"] + [
            {"role": "user", "content": question},
            {"role": "assistant", "content": json.dumps(turn, ensure_ascii=False, allow_nan=False)},
        ])
        return turn
