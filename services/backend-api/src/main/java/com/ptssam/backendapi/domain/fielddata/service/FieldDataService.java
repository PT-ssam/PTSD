package com.ptssam.backendapi.domain.fielddata.service;

import com.ptssam.backendapi.domain.fielddata.dto.FieldDataModels.CreateRequest;
import com.ptssam.backendapi.domain.fielddata.dto.FieldDataModels.Detail;
import com.ptssam.backendapi.domain.fielddata.dto.FieldDataModels.QaInput;
import com.ptssam.backendapi.domain.fielddata.dto.FieldDataModels.Summary;
import com.ptssam.backendapi.domain.fielddata.repository.FieldDataRepository;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.transaction.ReactiveTransactionManager;
import org.springframework.transaction.reactive.TransactionalOperator;
import org.springframework.web.server.ResponseStatusException;
import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;

import java.util.List;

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

    public Mono<Detail> find(long userId, long id) {
        return repository.find(userId, id)
                .switchIfEmpty(Mono.error(notFound()))
                .flatMap(summary -> repository.items(id).collectList().map(items -> new Detail(summary, items)));
    }

    // 출처 권한을 먼저 확인하고, 임베딩 완료 후 저장 트랜잭션에서 권한을 다시 검증한다.
    public Mono<Detail> create(long userId, CreateRequest request) {
        Long sourceProjectId = request.sourceProjectId();
        Mono<Void> sourceCheck = sourceProjectId == null ? Mono.empty()
                : repository.ownsSourceProject(userId, sourceProjectId)
                        .filter(Boolean.TRUE::equals).switchIfEmpty(Mono.error(notFound())).then();
        var questions = request.qaItems().stream().map(QaInput::question).map(String::strip).toList();
        return sourceCheck.then(Mono.defer(() -> embedding.embed(questions))).flatMap(vectors -> transactions.transactional(
                repository.insert(userId, request.title().strip(), sourceProjectId)
                        .switchIfEmpty(Mono.error(notFound()))
                        .flatMap(id -> Flux.range(0, vectors.size()).concatMap(index ->
                                        repository.insertItem(id, request.qaItems().get(index), FieldQuestionEmbedding.MODEL, vectors.get(index))
                                                .filter(count -> count == 1)
                                                .switchIfEmpty(Mono.error(new ResponseStatusException(
                                                        HttpStatus.BAD_REQUEST, "사용할 수 없는 심사 분야입니다."))))
                                .then(Mono.defer(() -> find(userId, id))))));
    }

    public Mono<Void> delete(long userId, long id) {
        return repository.delete(userId, id).filter(Boolean.TRUE::equals).switchIfEmpty(Mono.error(notFound())).then();
    }

    private static ResponseStatusException notFound() {
        return new ResponseStatusException(HttpStatus.NOT_FOUND, "현장데이터 또는 조회 범위를 찾을 수 없습니다.");
    }
}
