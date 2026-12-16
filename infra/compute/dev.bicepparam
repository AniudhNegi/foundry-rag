using './main.bicep'

param environment = 'dev'
param deployApproved = false
param location = ''
param namePrefix = 'offline-dev'
param registryName = 'offlineregistry'
param storageName = 'offlinestorage'
param vaultName = 'offlinevault'
param registrySku = ''
param storageSku = ''
param vaultSku = ''
param functionPlanSku = {}
param functionRuntime = {}
param functionScale = {}
param network = {}
param workloads = []
param job = {}
