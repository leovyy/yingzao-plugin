// Host adapter. Supply only explicitly authorized, independent, freshly claimed
// steps and a unique attempt ID. The model remains the host's image tool.
(async function dispatchImages(items, options = {}) {
  const unwrap = reply => {
    if (reply.isError) throw new Error(reply.content?.[0]?.text || '映造回执失败');
    return reply.structuredContent ?? JSON.parse(reply.content[0].text);
  };
  const attempt = options.attempt || globalThis.crypto?.randomUUID?.() || Date.now().toString(36) + Math.random().toString(36);
  const externalStep = options.externalStep || (async args => unwrap(await tools.mcp__yingzao_api__plugin_external_step(args)));
  const generate = options.generate || (args => tools.image_gen__imagegen(args));
  const observe = options.observe || (() => {});
  const save = options.save || (async ({claim}, result, returned) => {
    const match = /^data:image\/(?:png|jpeg|webp|gif);base64,([A-Za-z0-9+/=]+)$/.exec(result.image_url);
    if (!match) throw Error('宿主返回中没有可归档的原图。');
    const image = match[1], partSize = 512 * 1024;
    const request_id = reservationId + '-' + claim.id.slice(0, 64);
    return async () => {
      for (let offset = 0; offset < image.length; offset += partSize) {
        const data = image.slice(offset, offset + partSize), final = offset + data.length === image.length;
        const reply = unwrap(await tools.mcp__yingzao_api__plugin_image_output({
          project_id: claim.project_id, step_id: claim.id, claim_token: claim.claim_token,
          request_id, offset, data, final, ...(final?{source_returned_at:returned/1000}:{})
        }));
        if (final && reply.status !== 'returned') throw Error('原图尚未登记。');
      }
    };
  });
  if (!attempt || !items.length) throw new Error('需要本次批号与已授权工序。');
  const keys = items.map(({claim}) => JSON.stringify([claim.project_id, claim.id]));
  if (new Set(keys).size !== keys.length) throw new Error('批次中工序重复。');
  const reservationId = globalThis.crypto?.randomUUID?.() || Date.now().toString(36) + Math.random().toString(36);

  async function progress(item, sequence, phase, message) {
    const {claim} = item;
    return externalStep({
      action: 'progress', project_id: claim.project_id, step_id: claim.id,
      claim_token: claim.claim_token, sequence,
      event: {phase, message, wait_for_capacity: true, batch_id: attempt, reservation_id: reservationId, observed_at: Date.now() / 1000,
              session_id: claim.session_id, scene_id: claim.scene_id}
    });
  }
  // Reserve each original claim durably before any model invocation. Sequence
  // conflicts isolate racing writers; a lost or uncertain response never
  // becomes a fresh image request.
  const outcomes = new Array(items.length);
  async function launchAvailable(indices) {
    const reservations = await Promise.allSettled(indices.map(async index => {
      const item = items[index];
      const {claim, prompt} = item;
      const row = await externalStep({action: 'get', project_id: claim.project_id, step_id: claim.id});
      if (row.status !== 'claimed' || row.sequence !== 0 || row.lease_state !== 'active' ||
          row.owner !== claim.owner || row.session_id !== claim.session_id || row.scene_id !== claim.scene_id ||
          row.prompt_execution?.prompt_sha256 !== prompt.prompt_sha256 ||
          !['imagegen', 'image_gen', 'image_gen.imagegen', 'image_gen__imagegen'].includes(row.prompt_execution?.target_tool) ||
          row.prompt_execution?.status !== 'prepared_not_dispatched') {
        throw new Error('原工序不再是首次待派发状态，须核对原回执。');
      }
      const admission = await progress(item, 1, 'waiting', '已预留本次宿主批次，等待提交。');
      if (admission?.image_admission === 'waiting') return null;
      return row.prompt_execution.tool_arguments;
    }));
    const launched = [];
    const deferred = [];
    // Some hosts queue status tools behind long media tools. Enqueue all
    // dispatch notices first, without awaiting them, in this same launch turn.
    const reports = reservations.map((reservation, index) => reservation.status === 'fulfilled' && reservation.value
      ? progress(items[indices[index]], 2, 'executing', '宿主开始派发生图，等待原工具回执。').then(() => null, error => String(error))
      : null);
    // Deliberately no await in this loop. Project boundaries, telemetry and
    // slow submissions must never serialize independent host tool calls.
    for (const [position, reservation] of reservations.entries()) {
      const index = indices[position];
      if (reservation.status === 'fulfilled' && !reservation.value) { deferred.push(index); continue; }
      if (reservation.status === 'rejected') {
        outcomes[index] = {key: keys[index], status: 'not_launched', error: String(reservation.reason)};
        continue;
      }
      const started = Date.now();
      try {
        const result = Promise.resolve(generate(reservation.value));
        // Observe rejection immediately even while another image is returning.
        launched.push({index, started, report: reports[position], result: result.then(value => ({value, returned: Date.now()}), error => ({error: String(error), returned: Date.now()}))});
      } catch (error) {
        launched.push({index, started, report: reports[position], result: Promise.resolve({error: String(error), returned: Date.now()})});
      }
    }
    try { observe(launched.map(({index, started}) => ({key: keys[index], started}))); }
    catch { /* Telemetry cannot interrupt saving a live request. */ }
    const finished = Promise.all(launched.map(async ({index, started, report, result}) => {
      const item = items[index];
      const received = await result;
      const outcome = {key: keys[index], started, returned: received.returned};
      try {
        if ('error' in received) throw Error(received.error);
        // Save the original return before waiting on status writes. The submit
        // callback must bind the original prompt, file hash and tool receipt.
        const submit = await save(item, received.value, received.returned);
        outcome.progress_error = await report;
        await submit();
        outcome.status = 'returned';
      } catch (error) {
        outcome.status = 'needs_reconciliation';
        outcome.error = String(error);
        outcome.progress_error = await report;
        // A late checkpoint callback can race a successful recovery of this
        // exact host return. Confirm the original receipt before downgrading it.
        const requestId = received.value?.output_hint?.match(/[\\/](exec-[\da-f-]+)\.png by default/i)?.[1];
        if (requestId) {
          try {
            const row = await externalStep({action:'get', project_id:item.claim.project_id, step_id:item.claim.id});
            if (row.status === 'returned' && row.tool_receipt?.request_id === requestId &&
                row.tool_receipt.operation_id === item.claim.operation_id &&
                row.tool_receipt.prompt_sha256 === item.prompt.prompt_sha256 && row.files?.some(file=>file.sha256)) {
              outcome.status = 'returned';
              outcome.reconciled = true;
            }
          } catch { /* Preserve the original error when confirmation is unavailable. */ }
        }
        if (outcome.status !== 'returned' && !outcome.progress_error) {
          try { await progress(item, 3, 'waiting', '原请求待核对，保留已返回文件。'); }
          catch (reportError) { outcome.progress_error = String(reportError); }
        }
      }
      outcomes[index] = outcome;
    }));
    return {deferred, finished};
  }
  const batches = [];
  let pending = items.map((_, index) => index);
  while (pending.length) {
    const round = await launchAvailable(pending);
    batches.push(round.finished);
    pending = round.deferred;
    if (pending.length) await new Promise(resolve => setTimeout(resolve, 1500));
  }
  await Promise.all(batches);
  return outcomes;
})
