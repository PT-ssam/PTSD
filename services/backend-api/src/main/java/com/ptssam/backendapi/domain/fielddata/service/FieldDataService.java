package com.ptssam.backendapi.domain.fielddata.service;

import com.ptssam.backendapi.domain.fielddata.dto.FieldDataModels.CreateRequest;
import com.ptssam.backendapi.domain.fielddata.dto.FieldDataModels.Detail;
import com.ptssam.backendapi.domain.fielddata.dto.FieldDataModels.QaInput;
import com.ptssam.backendapi.domain.fielddata.dto.FieldDataModels.Summary;
import com.ptssam.backendapi.domain.fielddata.dto.FieldDataModels.QaUpdateRequest;
import com.ptssam.backendapi.domain.fielddata.dto.FieldDataModels.TrashItem;
import com.ptssam.backendapi.domain.fielddata.dto.FieldDataModels.UpdateRequest;
import com.ptssam.backendapi.domain.fielddata.repository.FieldDataRepository;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.transaction.ReactiveTransactionManager;
import org.springframework.transaction.annotation.Isolation;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.transaction.reactive.TransactionalOperator;
import org.springframework.web.server.ResponseStatusException;
import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;

import java.time.OffsetDateTime;
import java.util.List;
import java.util.Objects;

@Service
public class FieldDataService {
    private final FieldDataRepository repository;
    private final FieldQuestionEmbedding embedding;
    private final TransactionalOperator transactions;

    FieldDataService(FieldDataRepository repository, FieldQuestionEmbedding embedding,
                     ReactiveTransactionManager transactionManager) {
        this.repository = repository;
        this.embedding = embedding;
        this.transactions = TransactionalOperator.create(transactionManager);
    }

    public Mono<List<Summary>> list(long userId) {
        return repository.list(userId).collectList();
    }

    @Transactional(readOnly = true, isolation = Isolation.REPEATABLE_READ)
    public Mono<Detail> find(long userId, long id) {
        return repository.find(userId, id)
                .switchIfEmpty(Mono.error(notFound()))
                .flatMap(summary -> repository.items(id).collectList()
                        .flatMap(items -> repository.linkedPersonaCount(userId, id)
                                .map(count -> new Detail(summary, items, count))));
    }

    // 출처 권한을 먼저 확인하고, 임베딩 완료 후 저장 트랜잭션에서 권한을 다시 검증한다.
    public Mono<Detail> create(long userId, CreateRequest request) {
        Long sourceProjectId = request.sourceProjectId();
        Mono<Void> sourceCheck = sourceProjectId == null ? Mono.empty()
                : repository.ownsSourceProject(userId, sourceProjectId)
                        .filter(Boolean.TRUE::equals).switchIfEmpty(Mono.error(notFound())).then();
        var questions = request.qaItems().stream().map(QaInput::question).map(String::strip).toList();
        return sourceCheck.then(Mono.defer(() -> embedding.embed(questions))).flatMap(vectors -> transactions.transactional(
                repository.insert(userId, request.title().strip(), sourceProjectId,
                                Objects.requireNonNullElse(request.result(), "UNKNOWN"))
                        .switchIfEmpty(Mono.error(notFound()))
                        .flatMap(id -> Flux.range(0, vectors.size()).concatMap(index ->
                                        repository.insertItem(id, request.qaItems().get(index), FieldQuestionEmbedding.MODEL, vectors.get(index))
                                                .filter(count -> count == 1)
                                                .switchIfEmpty(Mono.error(new ResponseStatusException(
                                                        HttpStatus.BAD_REQUEST, "사용할 수 없는 심사 분야입니다."))))
                                .then(Mono.defer(() -> find(userId, id))))));
    }

    public Mono<List<TrashItem>> trash(long userId, int page, int size, OffsetDateTime beforeDeletedAt, Long beforeId) {
        if (page < 0 || size < 1 || size > 50 || (beforeDeletedAt == null) != (beforeId == null)
                || (beforeId != null && (page != 0 || beforeId < 1))) {
            return Mono.error(new ResponseStatusException(HttpStatus.BAD_REQUEST, "페이지 범위를 확인해 주세요."));
        }
        return repository.trash(userId, (long) page * size, size, beforeDeletedAt, beforeId).collectList();
    }

    public Mono<Void> restore(long userId, long id) {
        return repository.restore(userId, id).filter(Boolean.TRUE::equals).switchIfEmpty(Mono.error(notFound())).then();
    }

    public Mono<Detail> update(long userId, long id, UpdateRequest request) {
        String title = request.title() == null ? null : request.title().strip();
        if ((title != null && title.isBlank()) || (title == null && request.result() == null)) {
            return Mono.error(new ResponseStatusException(HttpStatus.BAD_REQUEST, "수정할 현장데이터 정보를 확인해 주세요."));
        }
        return transactions.transactional(repository.update(userId, id, title, request.result())
                .filter(Boolean.TRUE::equals).switchIfEmpty(Mono.error(notFound()))
                .then(Mono.defer(() -> find(userId, id))));
    }

    // 임베딩이 끝난 뒤 자료를 잠그고 질문과 벡터를 같은 트랜잭션에 저장한다.
    public Mono<Detail> addQuestion(long userId, long id, QaInput input) {
        return requireOwnedQuestion(userId, id, null)
                .then(Mono.defer(() -> embedding.embed(List.of(input.question().strip()))))
                .flatMap(vectors -> transactions.transactional(lockActive(userId, id)
                        .then(repository.questionCount(id))
                        .flatMap(count -> count >= 24
                                ? Mono.error(new ResponseStatusException(HttpStatus.CONFLICT, "현장 질문은 최대 24개까지 등록할 수 있습니다."))
                                : requireActiveField(repository.insertItem(id, input, FieldQuestionEmbedding.MODEL, vectors.getFirst())))
                        .then(repository.bumpQuestionVersion(id))
                        .then(Mono.defer(() -> find(userId, id)))));
    }

    // 질문 본문·벡터를 함께 바꾸고 기존 출처와 질문 ID는 보존한다.
    public Mono<Detail> updateQuestion(long userId, long id, long questionId, QaUpdateRequest input) {
        var answer = input.answer();
        boolean hasAnswer = answer != null && !answer.isMissingNode();
        if ((input.question() != null && input.question().isBlank())
                || (hasAnswer && !answer.isNull() && (!answer.isString() || answer.asString().length() > 3000))
                || (input.personaFieldId() == null && input.question() == null && !hasAnswer)) {
            return Mono.error(new ResponseStatusException(HttpStatus.BAD_REQUEST, "수정할 질문 정보를 확인해 주세요."));
        }
        String question = input.question() == null ? null : input.question().strip();
        var withoutEmbedding = saveQuestionEdit(userId, id, questionId, input, hasAnswer, question, null);
        if (question == null) return withoutEmbedding;

        // 첫 트랜잭션에서 본문 변경이 필요할 때만 잠금을 풀고 임베딩을 요청한다.
        return withoutEmbedding.switchIfEmpty(Mono.defer(() -> embedding.embed(List.of(question))
                .flatMap(vectors -> saveQuestionEdit(userId, id, questionId, input, hasAnswer, question, vectors.getFirst()))));
    }

    private Mono<Detail> saveQuestionEdit(long userId, long id, long questionId, QaUpdateRequest input,
                                          boolean hasAnswer, String question, String vector) {
        return transactions.transactional(lockActive(userId, id)
                .then(repository.findQuestionText(id, questionId))
                .switchIfEmpty(Mono.error(notFound()))
                .filter(current -> vector != null || question == null || current.equals(question))
                .flatMap(current -> repository.updateItem(id, questionId, input, hasAnswer,
                                FieldQuestionEmbedding.MODEL, vector)
                        .switchIfEmpty(Mono.error(new ResponseStatusException(
                                HttpStatus.BAD_REQUEST, "사용할 수 없는 심사 분야입니다.")))
                        .flatMap(changed -> changed ? repository.bumpQuestionVersion(id) : Mono.empty())
                        .then(Mono.defer(() -> find(userId, id)))));
    }

    // 동시에 여러 질문을 삭제해도 자료에는 질문이 하나 이상 남는다.
    public Mono<Void> deleteQuestion(long userId, long id, long questionId) {
        return transactions.transactional(lockActive(userId, id)
                .then(requireOwnedQuestion(userId, id, questionId))
                .then(repository.questionCount(id))
                .flatMap(count -> count <= 1
                        ? Mono.error(new ResponseStatusException(HttpStatus.CONFLICT, "현장 질문은 한 개 이상 남겨야 합니다."))
                        : repository.deleteItem(id, questionId).filter(Boolean.TRUE::equals)
                                .switchIfEmpty(Mono.error(notFound())))
                .then(repository.bumpQuestionVersion(id)));
    }

    private Mono<Long> lockActive(long userId, long id) {
        return repository.lockActive(userId, id).switchIfEmpty(Mono.error(notFound()));
    }

    private Mono<Void> requireOwnedQuestion(long userId, long id, Long questionId) {
        return repository.ownsActive(userId, id, questionId)
                .filter(Boolean.TRUE::equals).switchIfEmpty(Mono.error(notFound())).then();
    }

    private static Mono<Long> requireActiveField(Mono<Long> updated) {
        return updated.filter(count -> count == 1).switchIfEmpty(Mono.error(new ResponseStatusException(
                HttpStatus.BAD_REQUEST, "사용할 수 없는 심사 분야입니다.")));
    }

    public Mono<Void> delete(long userId, long id) {
        return repository.delete(userId, id).filter(Boolean.TRUE::equals).switchIfEmpty(Mono.error(notFound())).then();
    }

    private static ResponseStatusException notFound() {
        return new ResponseStatusException(HttpStatus.NOT_FOUND, "현장데이터 또는 조회 범위를 찾을 수 없습니다.");
    }
}
