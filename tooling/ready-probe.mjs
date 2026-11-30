import {inspect} from 'node:util';
import {randomUUID} from 'node:crypto';
import {createRequire} from 'node:module';
import {pathToFileURL} from 'node:url';

async function checkSessionRequests(ctx, failures, verified) {
  const controller = ctx.reflect.get('sessionController');
  const presets = ctx.reflect.get('agentPresets');
  if (!controller || !presets) return;
  const profile = ctx.reflect.get('profileContext');
  const resolve = createRequire(profile.installAnchor).resolve;
  const {assembleContextFor} = await import(pathToFileURL(resolve('@deepseek-ai/dsh-agent')));
  const {ToolStep} = await import(pathToFileURL(resolve('@deepseek-ai/dsh-tools/pipeline')));
  const {createUserMessage} = await import(pathToFileURL(resolve('@deepseek-ai/dsh-llm')));
  const tools = ctx.reflect.get('tools');
  const prompt = ctx.reflect.get('systemPrompt');
  const gateway = ctx.reflect.get('typertGateway');
  const peer = ctx.reflect.get('connection').createPeer({principal: {kind: 'owner'}});
  for (const {id} of await presets.list()) {
    let toolSet;
    try {
      const created = await gateway.invoke({namespace: 'session', method: 'create', args: {
        request: {cwd: process.cwd(), agentPreset: id},
      }, peer});
      const found = await controller.resolveAgent(created.sessionId);
      if ('error' in found) throw found.error;
      const {agent} = found;
      const modelSelection = agent.model.current();
      const signal = AbortSignal.timeout(30000);
      const context = {...assembleContextFor(agent, signal), modelSelection};
      if (ToolStep) context.toolStep = ToolStep.capture(tools, agent);
      else context.toolSet = toolSet = await tools.resolve({agent, modelSelection, signal});
      const assembly = await prompt.assemble(context);
      JSON.stringify(assembly.tools);
      if (assembly.systemUpdates) {
        const record = (assembled, step) => {
          for (const {message, intent} of assembled.systemUpdates(false)) {
            agent.session.append('system/message', {turn: 1, step, message}, intent);
          }
        };
        record(assembly, 1);
        // A restored prefix is first visible on the request following the original message.
        agent.session.append('user/message', createUserMessage({
          source: {kind: 'agent-instructions', form: 'instructions', baseline: true, changes: []},
          content: [{type: 'text', text: 'Use metric units in this example.'}],
        }), {surfaceOp: 'append'});
        const resumed = await prompt.assemble({...context, toolStep: ToolStep.capture(tools, agent)});
        JSON.stringify(resumed.tools);
        record(resumed, 2);
      }
      if (process.env.DSH_DOCTOR_WARM_PYTHON === '1' && agent.ctx.get('ptcRuntime')?.language === 'python'
        && assembly.tools.some(tool => tool.name === 'run_code')) {
        await ctx.reflect.get('agents').withInitiator(agent, async () => {
          for (const [code, expected] of [['example_total = 40', null], ["print('result', example_total + 2)", 'result 42']]) {
            const {results} = await tools.execute({agent, signal, toolSet, toolStep: context.toolStep,
              calls: [{type: 'tool-call', id: randomUUID(), name: 'run_code',
                arguments: JSON.stringify({code, description: 'Check persistent Python state'})}],
            });
            const result = results[0]?.result;
            if (!result || result.isError) throw Error(result?.error?.message ?? 'Python produced no tool result');
            if (expected && !result.content.some(block => block.type === 'text' && block.text.includes(expected))) {
              throw Error('Python lost its variable between calls');
            }
          }
        });
        verified.python.push(id);
      }
      verified.presets.push(id);
    } catch (error) {
      failures.push({id: 'session-request', preset: id, error: error?.message ?? String(error)});
    } finally {
      toolSet?.dispose();
    }
  }
}

export const name = 'dsh-tooling-ready-probe';
export const inject = ['appReady','appExit'];
export function apply(ctx) {
  ctx.effect(() => ctx.appReady.onReady(async () => {
    const inactive=[];
    const verified = {presets: [], python: []};
    for(const entry of ctx.loader.entries()) {
      try { if(entry.disabled)continue; }catch(e){inactive.push({id:entry.id,error:e.message});continue;}
      if(entry.fiber?.state!==2)inactive.push({id:entry.id,name:entry.config?.name,state:entry.fiber?.state??'not imported'});
    }
    if(ctx.reflect.get('doctor')!==undefined) {
      try {
        // A missing App path stops the nested report before startup; still exercise the real Gateway.
        // DSH 0.2.1 起网关要求调用者 Peer；进程内用连接服务建本机所有者 Peer。
        const peer=ctx.reflect.get('connection')?.createPeer({principal:{kind:'owner'}});
        const report=await ctx.reflect.get('typertGateway').invoke({namespace:'doctor',method:'getReport',args:{options:{home:process.env.DSH_HOME,app:'/missing-binding-probe-app'}},peer});
        if(typeof report?.ok!=='boolean'||!Array.isArray(report.checks))throw Error('doctor/getReport 返回格式错误');
      }catch(error){inactive.push({id:'doctor-gateway',error:error.message});}
    }
    try { await checkSessionRequests(ctx, inactive, verified); }
    catch (error) { inactive.push({id:'session-request', error:error?.message ?? String(error)}); }
    // App only fails required core entries; doctor must also reject inactive optional plugins.
    if(inactive.length)for(const log of (Array.isArray(ctx.logger.buffer)?ctx.logger.buffer:[]))console.error('DSH_DOCTOR_LOG:'+inspect({name:log.name,args:log.args},{depth:5,colors:false}));
    console.log('DSH_DOCTOR_READY:'+JSON.stringify({ready:inactive.length===0,inactive,verified}));
    setImmediate(()=>ctx.appExit(inactive.length?1:0));
  }));
}
