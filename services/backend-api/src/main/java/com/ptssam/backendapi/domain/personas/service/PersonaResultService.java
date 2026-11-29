package com.ptssam.backendapi.domain.personas.service;

import com.ptssam.backendapi.domain.personas.dto.PersonaGenerationResult;
import com.ptssam.backendapi.domain.personas.dto.PersonaGenerationResult.Member;
import com.ptssam.backendapi.domain.personas.repository.PersonaResultRepository;
import com.ptssam.backendapi.domain.personas.repository.PersonaResultRepository.Job;
import com.ptssam.backendapi.domain.personas.repository.PersonaResultRepository.Target;
import com.ptssam.backendapi.global.db.JobLockTimeout;
import lombok.RequiredArgsConstructor;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.server.ResponseStatusException;
import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;

import java.util.List;
import java.util.UUID;
import java.util.regex.Pattern;

import static java.util.stream.Collectors.toSet;

@Service
@RequiredArgsConstructor
public class PersonaResultService {
    private static final int MAX_RESULT_MEMBERS = 10;
    private static final Pattern ERROR_CODE = Pattern.compile("[A-Z][A-Z0-9_]{0,63}");
    private final PersonaResultRepository results;
    private final JobLockTimeout lockTimeout;

    // 전송한 현재 시도만 처리한다. 같은 성공 콜백은 최초 결과를 유지하고 204로 응답한다.
    @Transactional
    public Mono<Void> apply(UUID jobId, PersonaGenerationResult result) {
        if (!valid(result)) return Mono.error(invalidResult());
        return lockTimeout.apply(results.lockJob(jobId)
                .switchIfEmpty(Mono.error(new ResponseStatusException(HttpStatus.NOT_FOUND, "생성 작업을 찾을 수 없습니다.")))
                .flatMap(job -> {
                    if (job.attemptNo() != result.attemptNo() || job.dispatchAttempts() == 0) return Mono.error(conflict());
                    if (job.initial() && "SUCCEEDED".equals(result.status())
                            && result.personas().size() != PersonaService.INITIAL_MEMBER_COUNT) {
                        return Mono.error(invalidResult());
                    }
                    boolean recovering = "FAILED".equals(job.status()) && "AI_JOB_LOST".equals(job.errorCode());
                    if ("SUCCEEDED".equals(job.status()) || "FAILED".equals(job.status())) {
                        if (job.status().equals(result.status()) && java.util.Objects.equals(job.errorCode(), result.errorCode())) {
                            return Mono.empty();
                        }
                        // 미접수로 기록한 상태는 같은 시도의 실제 AI 결과로 정정할 수 있다.
                        if (!recovering) return Mono.error(conflict());
                    }
                    if (job.initial() != (job.initialSetId() == null)) return Mono.error(conflict());
                    if ("FAILED".equals(result.status())) return results.markFailed(job, result.errorCode());
                    return saveAndPublish(job, result, recovering);
                }), "페르소나 생성 결과를 잠시 후 다시 전송해 주세요.");
    }

    // 작업 하나의 거절과 프로젝트 상태만 함께 갱신한다.
    @Transactional
    public Mono<Void> applyDispatchRejection(UUID jobId, int attemptNo) {
        return lockTimeout.apply(results.lockRejectedJob(jobId, attemptNo)
                .flatMap(job -> results.markFailed(job, "AI_DISPATCH_REJECTED")),
                "페르소나 생성 전송 결과를 잠시 후 다시 처리해 주세요.");
    }

    // 커스텀 작업은 프롬프트가 비어 있는 새 위원만 대상으로 삼는다. 기존 위원과 질문은 그대로 둔다.
    private Mono<Void> saveAndPublish(Job job, PersonaGenerationResult result, boolean recovering) {
        return results.lockTargets(job.setId()).collectList().flatMap(targets -> {
            var people = result.personas();
            if (targets.stream().anyMatch(t -> t.projectId() != job.projectId())) {
                return Mono.error(conflict());
            }
            var pending = targets.stream().filter(t -> t.prompt() == null).map(Target::id).collect(toSet());
            if ((job.initial() && pending.size() != targets.size())
                    || !pending.equals(people.stream().map(Member::personaId).collect(toSet()))) {
                return Mono.error(conflict());
            }
            return Flux.fromIterable(people).concatMap(person ->
                    results.savePrompt(person.personaId(), person.prompt())
                            .thenMany(Flux.fromIterable(person.questions())
                                    .concatMap(question -> results.addQuestion(person.personaId(), question))).then())
                    .then(results.publish(job, result.basePromptVersion(), recovering));
        });
    }

    private static boolean valid(PersonaGenerationResult result) {
        if (result.attemptNo() < 1) return false;
        if ("FAILED".equals(result.status())) {
            return result.errorCode() != null && ERROR_CODE.matcher(result.errorCode()).matches()
                    && result.personas() == null && result.basePromptVersion() == null;
        }
        List<Member> people = result.personas();
        return "SUCCEEDED".equals(result.status()) && result.errorCode() == null
                && text(result.basePromptVersion()) && result.basePromptVersion().length() <= 128
                && people != null && !people.isEmpty() && people.size() <= MAX_RESULT_MEMBERS
                && people.stream().allMatch(p -> p != null && p.personaId() > 0 && text(p.prompt())
                        && p.questions() != null && !p.questions().isEmpty()
                        && p.questions().stream().allMatch(q -> q != null && text(q.text())))
                && people.stream().map(Member::personaId).distinct().count() == people.size();
    }

    private static boolean text(String value) {
        return value != null && !value.isBlank() && value.indexOf(0) < 0;
    }

    private static ResponseStatusException invalidResult() {
        return new ResponseStatusException(HttpStatus.BAD_REQUEST, "생성 결과 형식이 올바르지 않습니다.");
    }

    private static ResponseStatusException conflict() {
        return new ResponseStatusException(HttpStatus.CONFLICT, "현재 생성 작업과 결과가 일치하지 않습니다.");
    }
}
